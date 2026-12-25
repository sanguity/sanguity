"""The phone app's Labs and one lab's page, in phone mode only: every value, flag, range, change, sentence and place on the
chart worked out here from series.ready, so the screens only write dates the phone's way and draw.

Labs is Labs' Latest (www/js/latest.js) over everything on file: each lab's latest result, its panels and their order
(labGroups, byFrequency), the change since the result before, what's flagged, and what's new since the person last left
it (latest_seen). A lab's page is its chart (trends.js drawChart, ranges.js rangeSteps), its results, and what the test is
(explain.js explainFind, the texts of explanations.py). tests/test_phone_labs.py runs the page's own code beside both.

A value, everywhere here: {"said": "11.4", "unit": "g/dL", "flag": "low", "high", "flagged" (its report flags it and says
neither way) or null, "flag_said": "Low", "range_said": "Range 11.7–15.5" or null, "place": 0 to 1 on a strip whose
middle half is the range, or null, "day": the person's day of it, "reported_said": "Reported 6.2 mmol/L, range 3.9–5.5" where
that's in another unit, or null, "note": "Critical on its report" where its report flags it so, "No reference range" where it has none and no flag, "Given in words, not judged
here" where it can't be told whether its report flags it, "given in words, not flagged by its report", or
null, "ahead_said": "Dated after today" or null}.

A result dated after today, in the person's zone, is among a lab's results and on its chart, marked, but it's never the
latest, flagged in a count or what a change is from. A lab with nothing else shows it, marked.

Which result leads, in Labs' row, its counts, its sentence and a lab's page, is _leads' alone to say, over all the lab's
latest day up to today has, numbers and words together:

- words known to be later than every number of the day lead, unless other words of that day are flagged
- else the latest flagged one leads, but for a number known to be within its range and known to be later than all of them.
  So a number with no range never leads over a flagged result of that day, nor do words that aren't flagged over flagged ones
- with nothing flagged the latest number leads, or the latest words where there's no number

One of two is known to be later where both have a time. A result with its day alone is read as that day's noon, and some
sources write one as midnight, so one at exactly 12:00 or 00:00 counts as having no time. A value that isn't printed as a
plain number ("<8") isn't known to be within its range. Of flagged ones at one time, High and Low go before one its report
flags and says neither way.

Beside one that isn't flagged is the latest flagged one of its day, else the latest of the other kind (words beside a
number, a number beside words), else the next latest. Beside a flagged one is what would lead, by the same rule, of the
other kind alone, else of the rest: so a flagged number and flagged words of one day are both there, unless a number in
range is known to be later. In Labs what's said with words is the number that would lead without them. Of more flagged ones of a kind the rest are only in the lists, the lab still counted.

That's on purpose unlike the web page, which goes by the time alone: hiding a flagged result is worse than a wrong order.
Between days the two are alike. Words that lead after a lab's numbers stand for it in Labs, as on the page: one row, by the
words, the number before them said with it, and the lab counts as they say. Where that number was flagged the sentence over
the list says so, and Flagged has the lab, though it isn't counted as outside. Words that lead at their number's own time
have a row beside its own, and so have flagged words beside a flagged number that leads.

Times on the chart are ms since 1970, as on the page's axis.
"""
import collections
import datetime
import decimal
import functools
import math
import re
import unicodedata

from . import explanations, lab_pages, latest_seen, ocr, phone_meds, plainwords, ranges, records, series, settings, summary
from .importers import common

SHOWS, SPANS = ("all", "outside", "since"), {"1y": 365, "2y": 730, "all": None}   # (core.js PRESET_DAYS)
SPAN = "2y"
ROWS, RESULTS, TEXTS = 200, 50, 50     # in one answer
ROOM, HALF = 160_000, 60_000          # and their bytes: an answer is 200 KB at most (_page)
AT_ONCE = 5                           # results at one time told apart in a row; its page has every one
POINTS, FLAGGED, COLUMNS = 200, 150, 49   # a chart's points (_thinned); 3 kinds of flag in 49 columns are under 150
NAME, SHORT, LONG = 200, 120, 2000    # characters of a name, of words in a row, and of words on a lab's page
IN_WORDS = "Results given in words"
GONE = "This lab isn't here any more. Labs lists the ones that are."
NO_SUCH = "There's no such choice here."
NO_LABS = "No lab results yet"
FIRST_LOOK = "This is your first look at Labs for this profile, so nothing is new yet: results that arrive after you leave it will be."
NOTHING_NEW = "Nothing new since you last looked."
NONE_IN_SPAN = "No results in this period. A longer period shows them."
NOT_WORKED_OUT = "change not worked out"
NOT_JUDGED = "given in words, not judged here"
NOT_FLAGGED = "given in words, not flagged by its report"
NO_RANGE = "no reference range"
CRITICAL = "critical on its report"   # (ranges.js CRITICAL_SAID)
AHEAD = "Dated after today"
# explain.js EXPLAIN_SAYS (test_phone_labs holds them to it)
GENERAL = "This is about the test in general, not about any result in these records."
REVIEWED, NOT_REVIEWED = "Reviewed by a clinician.", "Not reviewed by a clinician yet."
FLAG_SAID = {None: None, "low": "Low", "high": "High", "flagged": "Flagged"}
DAY_MS = series.DAY_MS


class Refused(ValueError):
    """A choice there isn't: str(e) is the sentence, which never repeats what was asked."""


# ---------------------------------------------------------------- a value, and what's said of it

def _cut(text, most):
    """A name, a value or a unit of the records' as it's said: on one line, with nothing in it that can't be seen."""
    text = plainwords.line(text)
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _begun(words):
    """Words that stand inside a sentence too, as they begin a line."""
    return words and words[0].upper() + words[1:]


def _ahead(p, today):
    return p.day > today.isoformat()


def range_said(words, in_words=False):
    """"Range 11.7–15.5", and "Range: Not detected" for one in words; None without."""
    return f"Range{':' if in_words else ''} {words}" if words else None


def _value(s, p, today, most=SHORT):
    """A result of series s, in numbers (series.Point) or words (series.Text), as every screen shows it."""
    v = {"said": _cut(p.said, most), "unit": "", "flag": p.flag, "flag_said": FLAG_SAID[p.flag], "range_said": None, "place": None,
         "day": p.day, "reported_said": None, "note": None, "ahead_said": AHEAD if _ahead(p, today) else None}
    if _in_words(p):   # (its range what the report expects, a word too)
        return {**v, "range_said": range_said(p.range_said, True) and _cut(range_said(p.range_said, True), most),
                "note": _begun(NOT_JUDGED if p.unknown else None if p.flag else NOT_FLAGGED)}
    return {**v, "unit": _cut(s.unit, SHORT), "range_said": range_said(p.range_said), "place": p.place,
            "note": _begun(CRITICAL if p.critical and p.flag else None if p.range_said or p.flag else NO_RANGE), "reported_said": p.reported and _cut(f"Reported {p.reported}".replace(", ref ", ", range "), most)}


def _page(items, start, most, make, room):
    """(make(item) for up to most of items from start, no more than fit in room bytes, where the next ones start or None)"""
    out, size = [], 0
    for x in items[start:start + most]:
        row = make(x)
        size += len(records._dumps(row))
        if out and size > room:
            break
        out.append(row)
    following = start + len(out)
    return out, following if out and following < len(items) else None


def _red(p):
    """How far a result goes before others at its time: High or Low, then flagged and neither way, then not flagged."""
    return 2 if p.flag in ("low", "high") else 1 if p.flag else 0


def _latest(points):
    """chartkit.js ckLast: every result at the latest time, a flagged one first (High or Low before one its report flags and
    says neither way, which the page leaves as they came). What's drawn last, not what leads (_leads)."""
    return sorted((p for p in points if p.t == points[-1].t), key=_red, reverse=True) if points else []


def _change(a, b):
    """lab-ledger.js labChgWords: from result a to b, to the places either is printed with; never from "<5" (labSure)."""
    if a.value is None or b.value is None or common.comparator(a.said) or common.comparator(b.said):
        return NOT_WORKED_OUT
    d = b.value - a.value
    amount = series._fixed(abs(d), max(a.decimals, b.decimals))
    return "no change" if not re.search("[1-9]", amount) else f"{'Up' if d > 0 else 'Down'} {amount}"


def _changes(points, last, clock):
    """latest.js ltChange: (the change to each of last from the result before their time, that one's day), or Nones. One of
    the same day not known to be before them is passed over with that day; of an earlier day it's the number that led it."""
    prev = next((p for p in reversed(points) if p.t < last[0].t), None)
    if prev and (prev.day != last[0].day or not _after(last[:1], [prev], clock)):
        before = [p for p in points if p.day < last[0].day]
        prev = _lead(_of_last_day(before), clock) if before else None
    return (_begun("; ".join(_change(prev, q) for q in last)), prev.day) if prev else (None, None)


def _age(day, today):
    """latest.js ltAge: (how long ago in words, whether it's a year or more)."""
    d = datetime.date.fromisoformat(day)
    n, years = (today - d).days, today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    if years >= 1:
        return f"last taken {years} year{'' if years == 1 else 's'} ago", True
    return "dated after today" if n < 0 else "today" if not n else "yesterday" if n == 1 else f"{n} days ago" if n < 14 else \
        f"{math.floor(n / 7 + .5)} weeks ago" if n < 61 else f"{math.floor(n / 30.44)} months ago", False


# the order localeCompare gives what isn't a letter or digit, before the digits, before the letters
_MARKS = {c: i for i, c in enumerate("\t\n\r \u00a0_-–—,;:!¡?¿.…·'’\"“”«»()[]{}@*/\\&#%`^°©®+±×<=>|~≤≥$£€")}


def _order(name):
    """A name's place as the page sorts names (localeCompare): its letters, then accents, then lower case first."""
    plain = [c for c in unicodedata.normalize("NFKD", name)]
    base = [c for c in plain if not unicodedata.combining(c)]
    return ([(0, _MARKS[c], "") if c in _MARKS else (1, 0, c) if c.isdigit() else (2, 0, c.casefold()) for c in base],
            [c for c in plain if unicodedata.combining(c)], [c != c.lower() for c in base])


# ---------------------------------------------------------------- the sentences over a list

def _unplaced(p):
    """ranges.js rangeUnplaced: whether a number given as a bound may be in or out of its range ("<60" against 15 to 60)."""
    c = "" if p.value is None or p.flag else common.comparator(p.said) or ""
    if not c or p.low is None and p.high is None:
        return False
    edge = p.range_said[0]   # ("<" or ">" where the limit itself is outside)
    if c[0] == "<":
        return bool(p.low) or p.high is not None and (p.value > p.high or p.value == p.high and c == "<=" and edge == "<")
    return p.high is not None or p.value < p.low or p.value == p.low and c == ">=" and edge == ">"


def _unplaced_said(k):
    """ranges.js unplacedWords"""
    return f"; {k:,} given only as above or below a number may be in or out of {'its' if k == 1 else 'their'} range" if k else ""


def in_all(those):
    """{a lab's name: how many of its results}, in the order given, of [(the name, how many)]: two labs of one name together."""
    out = {}
    for name, n in those:
        out[name] = out.get(name, 0) + n
    return out


def _some_in_words(names):
    """What a sentence over labs says of the results nobody judged, for ranges.js wordsNotJudged: how many. names: in_all's."""
    n = sum(names.values())
    return f"; {n:,} result{' is' if n == 1 else 's are'} in words" if names else ""


def not_compared(names):
    """The same where their labs are named, in a line of its own."""
    n, more = sum(names.values()), f" and {len(names) - 3:,} more" if len(names) > 3 else ""
    one = n == 1
    return f"{n:,} result{' is' if one else 's are'} in words, so Sanguity can't compare {'it' if one else 'them'} with a range: " \
           f"{', '.join(_cut(n, SHORT) for n in list(names)[:3])}{more}"


def _bare_said(bare, n, what=""):
    """ranges.js noRangeWords"""
    return f"; {bare:,} of {n:,}{what} came with {NO_RANGE}" if bare else ""


def _number_said(p, unit):
    """ranges.js flaggedNumber, without its mark: "6.9 mmol/L, high, critical on its report"."""
    number = " ".join(x for x in (_cut(p.said, SHORT), _cut(unit, SHORT)) if x)
    return ", ".join(x for x in (number, p.flag, p.critical and CRITICAL) if x)


def _flagged_before_said(xs, on):
    """lab-ledger.js flaggedBeforeSaid. xs: [(a series, its numbers before its latest result in words)], the flagged one first;
    on: a day as the person writes it."""
    said = []
    for s, last in xs[:3]:
        number = _number_said(last[0], s.unit)
        said.append(f"; {_cut(s.name, SHORT)}: latest given in words, before it {number}{',' if last[0].flag or last[0].critical else ''} on {on(last[0].day)}")
    return "".join(said) + (f"; {len(xs) - 3:,} more flagged before a result in words" if len(xs) > 3 else "")


def _ahead_said(ahead, others, new=False):
    """What's said of the labs with only results dated ahead, which the page's list doesn't have. others: whether something's
    said before it of the rest."""
    who = f"{ahead:,} more" if others else f"{ahead:,} labs" if ahead > 1 else "The one lab"
    return f"{who} {'has' if ahead == 1 else 'have'} only {'new ' if new else ''}results dated after today."


def _out_said(n, out, odd, unsure, new=False, bare=0, unplaced=0, before="", rest=False, earlier=0, latest="with a range", beside="", told=False, never=False):
    """lab-ledger.js labsOutWords: of n labs, out outside their range and odd flagged on their report alone at their latest
    result; unsure: those whose latest day has words that can't be told flagged or not (in_all); bare: how many of the n
    came with no range, unplaced: how many are a bound theirs can't place; before: _flagged_before_said's of those flagged before
    a latest result in words. rest: whether there are labs beside the n (_ahead_said). None for no labs.
    And of one day, where a result that isn't its latest may lead (_leads): earlier: how many of out and odd, or of the n where
    there are none, are so by a result known not to be their latest (_latest_of): it's the latest that latest says of. beside:
    "number" where some number that isn't outside has one of its own day that is, "number with a range" where a later one has none.
    told: whether those in words are said beside this sentence. never: whether no number of theirs at all is flagged, so there's no need
    to say it's of the latest."""
    if not n:
        return None
    k = out + odd
    its, when = "its" if k == 1 else "their", f"at {'their' if k > 1 else 'its'} latest{' new' if new else ''} result{'s' if k > 1 else ''}"
    if earlier:
        when += f" {latest}" if earlier == (k or n) else f" or {'their' if k else 'its'} latest {latest}"
    more = (_bare_said(bare, n) if bare < n else "") + _unplaced_said(unplaced) + before + ("" if told else _some_in_words(unsure))
    one = "One lab" if rest else "The one lab"
    if k:
        who = f"{one} is" if n == 1 else f"{k:,} of {n:,} labs {'is' if k == 1 else 'are'}"
        return f"{who} outside {its} reference range{f' or flagged by {its} report' if odd else ''} {when}{more}."
    if bare == n:
        return f"{f'{one} has no' if n == 1 else f'None of the {n:,} labs has a'} reference range {when}{more}."
    if unsure and beside:
        return f"No lab's latest{' new' if new else ''} {beside} is outside its reference range{more}."
    if unsure and never and not (earlier or before):
        return f"No{' new' if new else ''} number is outside its reference range{more}."
    who = "No number is" if unsure else f"{one} isn't" if n == 1 else f"None of the {n:,} labs is"
    return f"{who} outside its reference range {when}{more}."


# ---------------------------------------------------------------- Labs

# last: its latest results in numbers ([] with none), the first the one that leads or is beside, or an earlier day's; words: the
# one that leads, where that's words; ahead: whether nothing it could be judged by is dated up to today; beside: what _leads has
# beside; unsure: words of that day nobody judged, whether they lead or not; later: those of that day known to be later than what
# leads; outside: whether a number of that day is flagged; before: whether the words came after the numbers in last, so the lab is
# judged and listed by them alone; untold: how many of that day's results are words nobody judged
Row = collections.namedtuple("Row", "s last words ahead beside unsure later outside before untold", defaults=(False, None, None, (), False, False, 0))


def _timed(p, clock):
    """Whether a result has a time, not its day alone, which is read as that day's noon and written by some as its midnight
    (so noon and midnight themselves count as none)."""
    day = (datetime.date.fromisoformat(p.day).toordinal() - series._EPOCH) * DAY_MS
    return p.t not in (clock.from_wall(day), clock.from_wall(day + DAY_MS // 2))


def _after(results, ps, clock):
    """Those of results known to be later than every one of ps."""
    end = max(p.t for p in ps) if all(_timed(p, clock) for p in ps) else math.inf
    return [p for p in results if p.t > end and _timed(p, clock)]


def _in_words(p):
    return isinstance(p, series.Text)


def _within(p):
    """Whether a result is a number known to be within its range, so printed as a plain one: not "<8", nor "less than 8"."""
    return not (_in_words(p) or p.flag or p.value is None or p.low is None and p.high is None) and \
        series._shaped(p.said) and not common.comparator(p.said) and \
        (p.low is None or p.low <= p.value) and (p.high is None or p.value <= p.high)


def _last(ps):
    return max(ps, key=lambda p: (p.t, _red(p)), default=None)


def _lead(day, clock):
    """The one of a day's results that leads, as the module says. day: those of a lab, its numbers first, each kind oldest first."""
    flagged, numbers = [p for p in day if p.flag], [p for p in day if not _in_words(p)]
    if numbers and not any(map(_in_words, flagged)) and (words := [p for p in _after(day, numbers, clock) if _in_words(p)]):
        return _last(words)
    if flagged:
        return _last([p for p in _after(day, flagged, clock) if _within(p)] or flagged)
    return _last(numbers or day)


def _leads(day, clock):
    """(the one of a day's results that leads, the one beside it or None), as the module says. day: every one a lab has, as _lead's."""
    lead = _lead(day, clock)
    rest = [p for p in day if p is not lead]
    others = [p for p in rest if _in_words(p) != _in_words(lead)] or rest
    if lead.flag and others:
        return lead, _lead(others, clock)
    return lead, _last([p for p in rest if p.flag] or others)


def _of_last_day(results):
    day = max(p.day for p in results)
    return [p for p in results if p.day == day]


def _at_once(points, p):
    """A number and the others at its time, flagged ones first."""
    return [p, *sorted((x for x in points if x.t == p.t and x is not p), key=_red, reverse=True)]


def _rows(ss, clock, today, since=False):
    """latest.js renderLatest's rows: each lab's latest result up to today (since: of those new to the person). A lab whose
    only (new) ones are dated ahead has what it had before them, else the last of those. clock: the person's (series.zone)."""
    out = []
    for s in ss:
        fresh = [[p for p in ps if p.new or not since] for ps in (s.points, s.texts)]
        if not any(fresh):
            continue
        upto = lambda both: [[p for p in ps if not _ahead(p, today)] for ps in both]   # noqa: E731
        now = upto(fresh)
        points, texts = now if any(now) else next((x for x in (upto((s.points, s.texts)), fresh) if any(x)))
        day = _of_last_day(points + texts)
        lead, beside = _leads(day, clock)
        words = lead if _in_words(lead) else None
        number = _lead(_of_last_day(points), clock) if words and points else None if words else lead   # (of that day, or an earlier one)
        out.append(Row(s, _at_once(points, number) if number else [], words, not any(now), beside,
                       next((p for p in reversed(day) if _in_words(p) and p.unknown), None), _after(day, [lead], clock),
                       any(p.flag and not _in_words(p) for p in day), bool(words and number and words.t > number.t), sum(_in_words(p) and p.unknown for p in day)))
    return out


def _as_one(ss):
    """The series of one test, one for each of its units, as one: for which of its results leads."""
    if len(ss) == 1:
        return ss[0]
    return ss[0]._replace(points=tuple(sorted((p for s in ss for p in s.points), key=lambda p: p.t)),
                          texts=tuple(sorted((p for s in ss for p in s.texts), key=lambda p: p.t)))


def _flagged_before(ss, clock, today):
    """lab-ledger.js flaggedBeforeWords: {the id of a test's latest result, given in words: (the series of the last number before
    it, that number and the others at its time)}, where that number is flagged, over the test's results in every unit."""
    tests, out = {}, {}
    for s in ss:
        tests.setdefault(s.test or s.recorded, []).append(s)
    for of in tests.values():
        r, = _rows([_as_one(of)], clock, today)
        if r.before and r.last[0].flag and not r.ahead:
            out[id(r.words)] = next(s for s in of if any(p is r.last[0] for p in s.points)), r.last
    return out


def _beside(r):
    """What a lab's page has beside the results that lead: those at one time, or []. Words with nothing else that day have
    the lab's number of an earlier one."""
    if r.beside is None:
        return r.last if r.words else []
    if _in_words(r.beside):
        return [r.beside]
    return [] if not r.words and any(p is r.beside for p in r.last) else _at_once(r.s.points, r.beside)   # (at the same time: it's in "also")


def _flagged(r):
    """Whether a lab counts as outside or flagged."""
    return not r.ahead and (not r.before and any(p.flag for p in r.last) or bool(r.words and r.words.flag))


def _ranged(r):
    """Whether its latest in numbers has a range or a flag to go by."""
    return any(p.range_said or p.flag for p in r.last)


def _worded(r):
    """The words a lab has a row for in Labs: those that lead, or flagged ones beside a flagged number; None for none."""
    return r.words or (r.beside if r.beside and _in_words(r.beside) and r.beside.flag and r.last[0].flag else None)


def _latest_of(r):
    """Where what leads is known not to be the lab's latest, what it's the latest of, else ""."""
    by, numbers = r.words or r.last[0], [p for p in r.later if not _in_words(p)]
    if not r.later:
        return ""
    if _in_words(by) or numbers and not by.range_said or any(p.range_said for p in numbers):
        return "that can be judged"
    return "with a range" if by.range_said else "in numbers"


def _grouped(rows):
    """[(its panel or None, [its rows])] of the labs listed by a number, as labGroups has them, the most measured first; then
    those with something to say in words. None: the one group there is needs no name."""
    by = {}
    for r in sorted((r for r in rows if r.last and not r.before), key=lambda r: (-len(r.s.points), _order(r.s.name))):
        by.setdefault(r.s.panel, []).append((r, r.last))
    if series.OTHER in by:
        by[series.OTHER] = by.pop(series.OTHER)
    out = [(name if len(by) > 1 else None, labs) for name, labs in by.items()]
    words = sorted((r for r in rows if _worded(r)), key=lambda r: _order(r.s.name))
    return out + ([(IN_WORDS, [(r, [_worded(r)]) for r in words])] if words else [])


def _ids(ss):
    """An id for each series, the same whatever the list shows: its key, but for a second one with that key."""
    seen = collections.Counter()
    out = {}
    for s in ss:
        seen[s.key] += 1
        out[id(s)] = s.key if seen[s.key] == 1 else f"{s.key}-{seen[s.key]}"
    return out


def _head(s, last, clock, today, most=SHORT):
    """What leads a row and a lab's page: the latest results, how they changed and how old they are."""
    alone = _in_words(last[0]) or _ahead(last[0], today)
    change, day = (None, None) if alone else _changes(s.points, last[:AT_ONCE], clock)
    age, old = _age(last[0].day, today)
    return {"value": _value(s, last[0], today, most), "also": [_value(s, p, today) for p in last[1:AT_ONCE]],
            "change_said": change, "change_since": day, "age_said": age, "old": old}


def _before_said(r, before, on):
    """latest.js: the number before a lab's latest result in words, in the words' row; None for none. before: _flagged_before's."""
    s, last = before.get(id(r.words)) or (r.s, r.last if r.before else [])
    return f"Before it: {'; '.join(_number_said(p, s.unit) for p in last[:AT_ONCE])}, {on(last[0].day)}" if last else None


def _said_row(r, last, rid, clock, today, since, before, on):
    in_words = _in_words(last[0])
    return {"id": f"{rid}-words" if in_words else rid, "key": r.s.key, "name": _cut(r.s.name, NAME), **_head(r.s, last, clock, today),
            "new": since or (last[0].new if in_words else any(p.new for p in r.s.points)),
            "before_said": _before_said(r, before, on) if in_words else None}


def _noted(listed, before):
    """_flagged_before's of the words these rows have, but for a test that a row counts by a flagged number."""
    counted = {r.s.test for r in listed if not r.before and any(p.flag for p in r.last)}
    return {id(r.words): before[id(r.words)] for r in listed if id(r.words) in before and r.s.test not in counted}


def outside(rows, before):
    """The rows (_rows') of the labs that Labs counts as outside their range: those flagged at their latest result, or before one in words.
    before: _flagged_before's."""
    noted = _noted(rows, before)
    return [r for r in rows if _flagged(r) or id(r.words) in noted]


def _sentences(listed, before, on, since=False, named=()):
    """(how many of the labs of these rows (_rows) are outside their range at their latest result, or None for no labs; the
    sentence for when none is flagged). before: _flagged_before's; on: a day as the person writes it; named: the labs that are
    said to have words nobody judged beside it."""
    judged = [r for r in listed if not r.ahead]
    ahead, numbers = len(listed) - len(judged), [r for r in judged if r.last and not r.before]
    out = sum(any(p.flag in ("low", "high") for p in r.last) and not (_worded(r) and _worded(r).flag) for r in numbers)
    unsure = in_all((r.s.name, r.untold) for r in sorted((r for r in judged if r.unsure), key=lambda r: (not r.unsure.other, r in numbers)))
    # (with none flagged it's over them all, but where words nobody judged are named, which says no more than of the numbers)
    earlier = [of for r in [r for r in judged if _flagged(r)] or ([] if unsure else judged) if (of := _latest_of(r))]
    unranged = any(not p.range_said for r in judged for p in (*r.last, *r.later) if not _in_words(p))
    said = _out_said(len(judged), out, sum(map(_flagged, judged)) - out, unsure, since, sum(not _ranged(r) for r in numbers),
                     sum(any(map(_unplaced, r.last)) for r in numbers), _flagged_before_said([*_noted(judged, before).values()], on), ahead > 0,
                     len(earlier), earlier[0] if len(set(earlier)) == 1 else "that can be judged",
                     any(r.outside for r in numbers) and f"number{' with a range' if unranged else ''}",
                     set(unsure) <= set(named), not any(p.flag for r in judged for p in r.s.points))
    none = f"No lab's latest result {f'in numbers is flagged{_some_in_words(unsure)}' if unsure else 'is flagged'}." if judged else None
    return [" ".join(filter(None, [x, ahead and _ahead_said(ahead, bool(judged), since)])) or None for x in (said, none)]


def _on(db, uid):
    """A day as the person writes it (dates.js fmtD)."""
    return phone_meds._Dates(summary.time_zone(db, uid), settings.effective(db, None, uid)["dates.format"][0] or "").on


def labs_said(ss, clock, today, on, since=False, named=()):
    """Labs' sentence alone, as labs() has it, over the series ss (series.ready) as of the day today, or None for no labs.
    clock: the person's (series.zone); on: a day as they write it; named: _sentences'."""
    return _sentences(_rows(ss, clock, today, since), _flagged_before(ss, clock, today), on, since, named)[0]


def labs(db, pid, uid, show="all", after=0):
    """Labs, as routes_phone_labs.py says it."""
    if show not in SHOWS:
        raise Refused(NO_SUCH)
    # asked for first: what arrives meanwhile may be listed, but isn't marked as seen
    newest = db.execute("SELECT COALESCE(MAX(id), 0) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
    today, seen, since = settings.local_now(db, uid).date(), latest_seen.state(db, uid, pid)["seen"], show == "since"
    ss = series.ready(db, pid, today, uid)
    clock = series.zone(db, uid)
    ids, every, fresh = _ids(ss), _rows(ss, clock, today), _rows(ss, clock, today, True)
    before, on = _flagged_before(ss, clock, today), _on(db, uid)
    noted = _noted(every, before)
    listed, flagged = fresh if since else every, outside(every, before)
    here = _noted(listed, before) if since else noted
    said, none_flagged = _sentences(listed, before, on, since)
    rows = [(panel, r, last) for panel, rs in _grouped(flagged if show == "outside" else listed) for r, last in rs]
    shown, following = _page(rows, after, ROWS, lambda x: _said_row(x[1], x[2], ids[id(x[1].s)], clock, today, since, here, on), ROOM)
    groups, at = [], None
    for (panel, _, _), row in zip(rows[after:], shown):
        if not groups or panel != at:
            groups.append({"name": panel and _cut(panel, NAME), "labs": []})
        at = panel
        groups[-1]["labs"].append(row)
    none = None if rows else NO_LABS if not every else (NOTHING_NEW if seen else FIRST_LOOK) if since else none_flagged
    return {"counts": {"all": len(every), "outside": len(flagged), "since": len(fresh)},
            "said": said, "none_said": none, "looked": seen and clock.day(int(seen["at"] * 1000)), "newest": newest,
            "groups": groups, "next": following}


# ---------------------------------------------------------------- the chart

def _window(ss, points, span, today_end):
    """The chart's first and last moment. A span of years ends the day after the latest result of any lab, one dated
    ahead aside, as the page's periods end after the latest record; all: this lab's own results, with a margin."""
    if SPANS[span]:
        end = max((min(s.points[-1].t, today_end) for s in ss if s.points), default=today_end) + DAY_MS
        return end - SPANS[span] * DAY_MS, end
    pad = (points[-1].t - points[0].t) * .02 + DAY_MS   # (core.js allSpan)
    return points[0].t - pad, points[-1].t + pad


def _thinned(points, start, end):
    """The points to draw, 200 at most, chosen by the picture (chartkit.js ckDecimate, with wider columns): the first and
    the last, every flagged one, and each column of the plot's lowest and highest. With over 150 flagged, some two to a
    dot's width, each column's lowest low, highest high and highest otherwise flagged one stand for the rest."""
    if len(points) <= POINTS:
        return list(points)

    column = lambda i, columns: min(columns - 1, int((points[i].t - start) * columns / (end - start)))   # noqa: E731

    def ends(which, columns):
        by = {}
        for i in which:
            c = column(i, columns)
            lo, hi = by.get(c, (i, i))
            by[c] = (i if points[i].value < points[lo].value else lo, i if points[i].value > points[hi].value else hi)
        return {i for pair in by.values() for i in pair}
    keep = {0, len(points) - 1}
    flagged = [i for i, p in enumerate(points) if p.flag]
    if len(flagged) > FLAGGED:
        by = {}
        for i in flagged:
            p, at = points[i], (column(i, COLUMNS), points[i].flag)
            if at not in by or (p.value < points[by[at]].value if p.flag == "low" else p.value > points[by[at]].value):
                by[at] = i
        flagged = by.values()
    keep |= set(flagged)
    columns = POINTS // 2
    while columns and len(more := keep | ends(range(len(points)), columns)) > POINTS:
        columns = columns * 3 // 4
    return [points[i] for i in sorted(more if columns else keep)]


def _bands(points, start, end):
    """ranges.js rangeSteps: the range as steps in time, each result's own. With more than 200, those of the points drawn
    alone, so that each lies in or out of its band as its flag says."""
    steps = lambda ps: ranges.steps([(p.t, p.low, p.high, p.range_said) for p in ps], start, end)   # noqa: E731
    out = steps(points)
    if len(out) > POINTS:
        out = steps(_thinned(points, start, end))
    return [{"from": a, "to": b, "low": lo, "high": hi, "said": f"Range {said}"} for a, b, lo, hi, said in out]


def _axis(values, bands):
    """trends.js drawChart's value axis: its (low, high), room for the ranges and 8% over and under."""
    lows, highs = ([b[k] for b in bands if b[k] is not None] for k in ("low", "high"))
    lo, hi = min(values + lows), max(values + highs)
    if lo == hi:
        lo, hi = lo - (abs(lo) * .1 or 1), hi + (abs(hi) * .1 or 1)
    pad = (hi - lo) * .08
    lo, hi = lo - pad, hi + pad
    if lo < 0 and min(values) >= 0:
        lo = max(lo, -pad * .5)
    return (lo, hi) if math.isfinite(lo) and math.isfinite(hi) else (min(values), max(values))


def _levels(lo, hi):
    """chartkit.js niceTicks and ckNum: about five round numbers up the axis, each with its words."""
    step = (hi - lo) / 5
    if not (math.isfinite(step) and step > 1e-300):
        return []
    mag = 10.0 ** math.floor(math.log10(step))
    step = next((m * mag for m in (1, 2, 2.5, 5, 10) if (hi - lo) / (m * mag) <= 5), 10 * mag)
    out, v = [], math.ceil(lo / step) * step
    while v <= hi + min(1e-9, step / 1000) and len(out) < 8:   # (8: a step too small to move a number so large)
        y = float(series._fixed(v, 10)) or 0.0   # (never "-0")
        out.append({"y": y, "said": f"{decimal.Decimal(repr(y)):f}".removesuffix(".0")})
        v += step
    return out


_STEPS = [(1, "day"), (2, "day"), (7, "day"), (14, "day"), (1, "month"), (2, "month"), (3, "month"), (6, "month"),
          *((n, "year") for n in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000))]   # (chartkit.js CK_STEPS, and on)
_LONG = {"day": 1, "month": 30.44, "year": 365.25}
TICKS = 5   # side by side under a phone's plot


def _ticks(clock, start, end):
    """chartkit.js ckStepTicks, of the smallest step with room for its labels: each the start of a day, month or year on
    the person's clock. by says which, so how much of day the app writes."""
    first = datetime.date.fromisoformat(clock.day(int(start)))
    for n, by in _STEPS:
        if (end - start) / DAY_MS / (n * _LONG[by]) > TICKS + 1:
            continue
        if by == "day":
            d = first.toordinal() - series._EPOCH   # a day's number since 1970, a Thursday
            d -= (d + 3) % 7 if n >= 7 else 0        # Mondays, every other one by its week's number
            d += 7 if n == 14 and (d + 4) // 7 % 2 else 1 if n == 2 and d % 2 else 0
            days = [datetime.date.fromordinal(x) for k in range(TICKS + 3)
                    if 1 <= (x := d + k * n + series._EPOCH) <= datetime.date.max.toordinal()]
        elif by == "month":
            m = first.year * 12 + (first.month - 1) // n * n
            days = [datetime.date(x // 12, x % 12 + 1, 1) for k in range(TICKS + 3) if (x := m + k * n) < 120000]
        else:
            days = [datetime.date(y, 1, 1) for k in range(TICKS + 3) if 1 <= (y := first.year // n * n + k * n) <= 9999]
        out = [{"t": t, "day": d.isoformat(), "by": by} for d in days
               if start <= (t := clock.from_wall((d.toordinal() - series._EPOCH) * DAY_MS)) <= end]
        if len(out) <= TICKS:
            return out
    return []


def _marks(clock, milestones, start, end):
    """The person's milestones in the chart's time (store.js MILESTONES), each at its day's noon."""
    out = []
    for m in milestones if isinstance(milestones, list) else []:
        t = clock.instant(m["date"][:10]) if isinstance(m, dict) and re.match(r"\d{4}-\d\d-\d\d", str(m.get("date") or ""), re.ASCII) else None
        if t is not None and start <= t <= end:
            out.append({"t": t, "day": m["date"][:10], "label": _cut(str(m.get("label") or "Milestone"), SHORT)})
    return sorted(out, key=lambda m: m["day"])


def _chart_said(s, points, today, clock):
    """trends.js labSays, the chart in words, without its days: how many results, the latest, how many are dated ahead, how
    many are flagged, and the ranges where they differ. Where the number that leads its latest day (_leads) isn't known to be
    the latest, up to three of that day, it first and flagged ones before others, in no order of time."""
    upto = [p for p in points if not _ahead(p, today)]
    n, last, flags = len(points), _latest(upto), [p.flag for p in points if p.flag]
    words = lambda p: (p.range_said or "").removesuffix(series.FROM_SETTINGS)   # noqa: E731
    unit = _cut(s.unit, SHORT)
    one = lambda p: f"{_cut(p.said, SHORT)} {unit}".strip()   # noqa: E731
    flagged = lambda p: f"{one(p)}, {p.flag}" if p.flag else one(p)   # noqa: E731
    each = [f"{flagged(p)}{f' ({words(p)})' if words(p) else ''}" for p in last[:AT_ONCE]]
    out = f"{_cut(s.name, NAME)}: {n:,} result{'' if n == 1 else 's'}"
    day = _of_last_day(upto) if upto else []
    lead = _leads(day, clock)[0] if day else None
    rest = [p for p in day if p.t != lead.t]
    if rest and not _after([lead], rest, clock):
        rest = sorted((p for p in day if p is not lead), key=lambda p: (-_red(p), -p.t))
        each = [flagged(p) for p in [lead, *rest][:3]] + ([f"{len(day) - 3:,} more"] if len(day) > 3 else [])
        out += f", on the latest day {'; '.join(each)}"
    elif last:
        out += f", latest {f'{len(last)} results: ' + '; '.join(each) if len(last) > 1 else one(last[0])}"
    if n > len(upto):
        out += f", {n - len(upto):,} dated after today"
    if flags:   # (ranges.js flaggedWords)
        out += f", {len(flags):,} outside reference range{' or flagged on their report' if 'flagged' in flags else ''}"
    differ = list(dict.fromkeys(filter(None, map(words, points))))   # (rangesDiffer)
    if len(differ) > 1:
        said = f"{', '.join(differ[:3])} and {len(differ) - 3} more" if len(differ) > 4 else f"{', '.join(differ[:-1])} and {differ[-1]}"
        out += f". Reference range differs between results: {said} {unit}".rstrip()
    return out + "."


def _chart(ss, s, span, today, clock, milestones):
    """(the span drawn, the chart), the chart None for a lab with no result in numbers. No span asked for: two years, or all
    where those don't hold its latest one."""
    every = [p for p in s.points if p.value is not None and math.isfinite(p.value)]
    if not every:
        return span or SPAN, None
    noon = clock.from_wall((today.toordinal() - series._EPOCH) * DAY_MS + DAY_MS // 2)   # (storeSpan's today: noon, and a day)
    shown = next((p for p in reversed(every) if not _ahead(p, today)), every[-1])
    for name in [span] if span else [SPAN, "all"]:
        start, end = _window(ss, every, name, noon + DAY_MS - 1)
        points = [p for p in every if start <= p.t <= end]
        if start <= shown.t <= end:
            break
    if not points:
        return name, {"said": NONE_IN_SPAN, "count": 0, "drawn_said": None, "from": start, "to": end, "points": [], "bands": [],
                      "low": None, "high": None, "levels": [], "ticks": _ticks(clock, start, end), "marks": []}
    bands = _bands(points, start, end)
    low, high = _axis([p.value for p in points], bands)
    drawn = _thinned(points, start, end)
    return name, {"said": _chart_said(s, points, today, clock), "count": len(points), "from": start, "to": end,
                  "drawn_said": f"Shows {len(drawn):,} of its {len(points):,} results." if len(drawn) < len(points) else None,
                  "points": [{"t": p.t, "y": p.value, "flag": p.flag, "said": _cut(p.said, SHORT), "day": p.day,
                              "ahead_said": AHEAD if _ahead(p, today) else None} for p in drawn],
                  "bands": bands, "low": low, "high": high, "levels": _levels(low, high), "ticks": _ticks(clock, start, end),
                  "marks": _marks(clock, milestones, start, end)}


# ---------------------------------------------------------------- what the test is

LOINC = re.compile(r"\d{1,7}-\d", re.ASCII)
# explain.js EXPLAIN_SPECIMENS: the words of a last "(…)" that make a name another test's than the one without it
SPECIMENS = frozenset("""urine urinary urinalysis ua ur csf cerebrospinal spinal stool stools feces faeces fecal faecal fluid
    fluids bf pleural peritoneal ascitic ascites synovial pericardial amniotic dialysate drain lavage bal vitreous gastric bile
    saliva salivary sweat sputum semen seminal breath tissue swab spot timed 24h 24hr 24hrs 24hour 24hours urin harn orina
    urina liquor""".split())


def _specimen(text):
    w = re.findall("[a-z0-9]+", text)
    return "".join(w) in ("u", "ua", "ur") or any(x in SPECIMENS or x == "24" and "24" + y in SPECIMENS for x, y in zip(w, [*w[1:], ""]))


def _found(index, code, name):
    """explain.js explainFind: which entry of an index is a lab's, by its LOINC code alone where it has one, else by its
    name in the records, else that without its last "(…)", unless that names a specimen; None for none."""
    if LOINC.fullmatch(code):
        return index["codes"].get(code)
    low = name.strip().lower()
    if low in index["names"]:
        return index["names"][low]
    cut = low.rfind("(") if low.endswith(")") else -1
    if cut < 0:
        return None
    q, bare = low[cut + 1:-1], low[:cut].rstrip()
    return index["names"].get(bare) if ")" not in q and (not _specimen(q) or _specimen(bare)) else None


def _about(ss, s):
    """(the self-hosted app's own words on the test, with whose they are, and a page about it), None for what there isn't."""
    code = next(x.code for x in ss if x.recorded == s.recorded)   # (a lab in two units is one test: the first's)
    texts, pages = explanations.index(), lab_pages.index()
    n, page = _found(texts, code, s.recorded), _found(pages, code, s.recorded)
    about = None
    if n is not None:
        e = texts["labs"][n]
        about = {"said": e["measures"], "why": e["why"], "general": GENERAL,
                 "source": f"{e['credit']}. {REVIEWED if e['reviewed'] is True else NOT_REVIEWED}"}
    return about, None if page is None else pages["pages"][page]


# ---------------------------------------------------------------- a search's

FOUND = 10     # labs in a search's answer
COMMON = 30    # tests whose texts have a word: with more ("blood", "cells") it finds none by it
DOES = re.compile(r"\bhelps?\b[^.;]*")   # in a text on a test, what it does ("helps control blood sugar"), not what it is
# (words that say nothing of any test)
SMALL = frozenset("""after all also and are called can for from has how into its made make makes many measures most mostly much other out some such test tests that
    the them they this through type uses what when which with""".split())


@functools.lru_cache(maxsize=1)
def _everyday():
    """What each test is, in the words of the texts on them (explanations.py), as a search reads a text."""
    return [ocr._flat(DOES.sub(" ", e["measures"])) for e in explanations.index()["labs"]]


def search(db, pid, uid, q, keys=None):
    """[{"key", "name", "under": its latest value and day}], FOUND at most: the labs q (as ocr._flat has it) finds, by the name they're shown or
    recorded by, then by another the list of labs has for them, then by a word of what the test is (_everyday): "sugar" finds Hemoglobin A1c and
    Glucose. The most measured first. keys: of these alone."""
    today, clock, on = settings.local_now(db, uid).date(), series.zone(db, uid), _on(db, uid)
    ss, texts = series.ready(db, pid, today, uid), explanations.index()
    word = re.compile(rf"\b{re.escape(q)}")
    told = {n for n, x in enumerate(_everyday()) if word.search(x)} if len(q) >= ocr.MIN_QUERY else set()
    says = not SMALL.issuperset(q.split()) and len(told) <= COMMON   # (else it's looked for in the names a lab is shown and recorded by alone)
    codes, found = {}, []
    for s in ss:
        code = codes.setdefault(s.recorded, s.code)   # (as _about has it)
        if keys is not None and s.key not in keys:
            continue
        names = [ocr._flat(x) for x in (s.name, s.recorded)]
        at = 0 if q in names else 1 if any(map(word.search, names)) else 2 if any(q in x for x in names) else None
        if at is None:
            known = says and common.canonical_lab(s.recorded, s.code)
            at = 3 if known and any(word.search(ocr._flat(x)) for x in (known, *common.lab_defs()[known].get("aliases", []))) else \
                4 if says and told and _found(texts, code, s.recorded) in told else None
        if at is not None:
            found.append((at, -len(s.points) - len(s.texts), _order(s.name), s))
    out = []
    for *_, s in sorted(found, key=lambda x: x[:3])[:FOUND]:
        r, = _rows([s], clock, today)
        p = r.words or r.last[0]
        said = _cut(p.said, 60) if _in_words(p) else " ".join(filter(None, (_cut(p.said, 60), _cut(s.unit, 40))))
        out.append({"key": s.key, "name": _cut(s.name, NAME), "under": f"{said}, {on(p.day)}"})
    return out


# ---------------------------------------------------------------- a lab's page

def lab(db, pid, uid, key, span="", after=0, texts_after=0):
    """One lab's page, as routes_phone_labs.py says it, or None where no lab has the key (series.find)."""
    if span and span not in SPANS:
        raise Refused(NO_SUCH)
    today = settings.local_now(db, uid).date()
    ss = series.ready(db, pid, today, uid)
    s = series.find(ss, key)
    return None if s is None else _lab(ss, s, today, series.zone(db, uid), settings.merged(db, pid, uid).get("milestones"), span, after, texts_after)


def sound(db, pid, uid):
    """Builds every lab's page: raises what one can't be built for (phone_try.py)."""
    today, clock, milestones = settings.local_now(db, uid).date(), series.zone(db, uid), settings.merged(db, pid, uid).get("milestones")
    ss = series.ready(db, pid, today, uid)
    for s in ss:
        _lab(ss, s, today, clock, milestones, "all", 0, 0)


def _lab(ss, s, today, clock, milestones, span, after, texts_after):
    """lab()'s, of s, one of the series ss."""
    r, = _rows([s], clock, today)
    lead, beside = [x and {**_head(s, x, clock, today, LONG), "from_said": _cut(x[0].source, NAME) or None}
                    for x in ([r.words] if r.words else r.last, _beside(r))]
    span, chart = _chart(ss, s, span, today, clock, milestones)
    about, page = _about(ss, s)

    row = lambda most: lambda p: {"value": _value(s, p, today, most), "from_said": _cut(p.source, NAME) or None, "new": p.new}   # noqa: E731
    results, following = _page(s.points[::-1], after, RESULTS, row(SHORT), HALF)
    texts, texts_next = _page(s.texts[::-1], texts_after, TEXTS, row(LONG), HALF)
    renamed = common._loose(s.name) != common._loose(s.recorded)   # (lab-panel.js: by the person or Sanguity)
    return {"key": s.key, "name": _cut(s.name, LONG), "recorded_said": f"In the records: {_cut(s.recorded, LONG)}" if renamed else None,
            "code": s.code if LOINC.fullmatch(s.code) else None, **lead, "beside": beside or None,
            "span": span, "chart": chart,
            "results": results, "next": following, "texts": texts, "texts_next": texts_next, "about": about, "page": page}
