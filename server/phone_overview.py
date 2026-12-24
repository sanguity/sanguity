"""The phone app's Overview, in phone mode only: the latest draw in one sentence, the labs outside their range, today's doses,
what a file brought, the next appointment and the backup, in one answer, so the screen holds no rule.

What another screen says too is that screen's: a lab's value, flag and range are phone_labs' (series.ready's), today's doses
are phone_meds' rows with the ids a tap sends. What only the web page's Overview has is here, each named after its
script: the latest draw (overview.js ovLastDraw), its sentence (lab-ledger.js drawFinding, ovHeadline), which labs are
listed as outside their range (ovKeyLabs, ovLeftOut), the next appointment (ovHeadline, inDays), and an import's records
counted (news.js newsCountsLine). tests/test_phone_overview.py runs the page's own code beside it.

Said otherwise than the page says it, so that it never says less than Labs does beside it: results with no reference range
are named as such, as nothing says whether they're in or out; of two results of a lab at one time the flagged one is its
latest, also within one import; and a draw's results are those of its day, else within two days of it, not every later one,
nor one of a draw hidden or put on another day by hand in place of its own. One dated after today, in the person's zone, is never the latest, from midnight on.
Nothing here says what a result means.

Kinds of record this version has no screen for (NO_SCREEN) aren't here, but where there's nothing else: what the records
hold is said then, counted.
"""
import collections
import datetime
import math
import re

from . import phone_backup, phone_labs, phone_meds, records, series, settings, units, whats_new
from .watch_store import import_counts

DAY_MS = series.DAY_MS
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


def _from(s, clock, draw, end):
    """(a lab's latest results in numbers from the draw, those it has in words): those of the draw's own day, else of a draw put
    on that day by hand, else those within two days of it; up to today, and none of a draw hidden or put elsewhere. Beside
    them a flagged one that is, where it's the day's latest, as Labs shows it: it adds its flag and takes none away."""
    day = clock.day(draw)

    def chosen(ps, last):
        near = [p for p in ps if abs(p.t - draw) <= 2 * DAY_MS and p.t < end]
        stand = [p for p in near if not p.hidden and p.moved in (None, day)]
        got = last([p for p in stand if p.day == day and not p.moved] or [p for p in stand if p.moved] or stand)
        return got + [p for p in phone_labs._latest([p for p in near if day in (p.day, p.moved)]) if p.flag and p not in got]
    return chosen(s.points, phone_labs._latest), chosen(s.texts, list)


def _finding(b, clock, results, draw):
    """drawFinding: how many of the latest draw's results are outside their range, or that none is; results: each lab with
    _from's. Of two at one time it's the lab's one result, by the flagged one, as on Labs. None with no result in numbers."""
    drawn, texts = [last for _, last, _ in results if last], [(s, xs) for s, _, xs in results if xs]
    if not drawn:
        return None
    unsure = _expected_first([(s.name, any(x.other for x in xs)) for s, xs in texts if any(x.unknown for x in xs)])
    flags = [{p.flag for p in last} - {None} for last in drawn]
    out = sum(bool(f & {"low", "high"}) for f in flags)
    odd = sum(f == {"flagged"} for f in flags) + sum(any(x.flag for x in xs) for _, xs in texts)
    n, bare, day = len(drawn), sum(not any(map(_ranged, last)) for last in drawn), _no_year(_on(b, clock, draw))
    if bare == n:
        said = f"{_n(n, 'result', 'results')} from the {day} draw, none with a reference range"
    elif out:
        said = f"{out:,} of {n:,} results from the {day} draw {'is' if out == 1 else 'are'} outside {'its' if out == 1 else 'their'} reference range"
    else:
        said = f"{'No result given in numbers' if unsure else 'Nothing'} from the {day} draw is outside its reference range"
    said += f"; {odd:,} {'is' if odd == 1 else 'are'} flagged on {'its' if odd == 1 else 'their'} report" if odd else ""
    said += (_unranged_said(bare) if bare < n else "") + (f"; {phone_labs._not_judged(unsure)}" if unsure else "")
    return re.sub(r"([^\W\d_]{3,}\.?) (\d{1,2})( draw)", "\\1\u00a0\\2\\3", said, count=1)   # (ovHeadline: a draw's month and day on one line)


def _headline(db, pid, uid, b, clock, ss, draw, end):
    """(the headline, the line under it): the latest draw's finding; where it has no result in numbers, Labs' own sentence
    over every lab, and whether any of that is the draw's."""
    results = [] if draw is None else [(s, *_from(s, clock, draw, end)) for s in ss]
    under = draw and f"Latest draw {_on(b, clock, draw)}"
    if said := _finding(b, clock, results, draw):
        return said, under
    worded = {id(x) for _, _, xs in results for x in xs}
    if under and not any(r.words and id(r.words) in worded for r in phone_labs._rows(ss, b.today)):
        under += ", with results in words alone" if worded else ", with no results here"
    said = phone_labs.labs(db, pid, uid)["said"]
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


def _outside(b, clock, ss, cfg, draw, end):
    """ovKeyLabs' list: each test outside its range, or flagged by its report, at its latest result up to today: a key lab however
    long ago, any other within two weeks of the latest draw. {"outside", "outside_said", "outside_notes"}."""
    test_of = {s["name"]: units.test_of(s) for s in b.data.get("labs") or [] if isinstance(s, dict) and isinstance(s.get("name"), str)}
    ids, (keys, picks), recent = phone_labs._ids(ss), _key_labs(ss, cfg), None if draw is None else draw - 14 * DAY_MS
    test = lambda s: test_of.get(s.recorded, s.recorded)   # noqa: E731
    near = lambda t: recent is not None and t >= recent   # noqa: E731
    upto = {id(s): [p for p in s.points if p.t < end] for s in ss}
    newest, words = {}, {}   # ovNewest, ovWords: {test: (its series, its latest result)}
    for s in ss:
        if upto[id(s)]:
            p, was = phone_labs._latest(upto[id(s)])[0], newest.get(test(s))
            if was is None or p.t > was[1].t or p.t == was[1].t and p.flag and not was[1].flag:
                newest[test(s)] = (s, p)
        for x in s.texts:
            was = words.get(test(s))
            if x.t < end and (was is None or x.t > was[1].t or x.t == was[1].t and x.flag and not was[1].flag):
                words[test(s)] = (s, x)
    out, unsure, rated = [], [], False   # out: [{s, p, key, said, old}]; rated: whether any looked at had a range or a flag to go by
    for name, (s, p) in newest.items():
        key = s.recorded in keys or name in keys
        rated = rated or _ranged(p) and (key or near(p.t))
        if not p.flag or not (key or near(p.t)):
            continue
        # its run of one flag, over the test's results in every unit
        run, k = sorted((q for x in ss if test(x) == name for q in x.points if q.t <= p.t), key=lambda q: (q.t, bool(q.flag), q is p)), 1
        while k < len(run) and run[-k - 1].flag == p.flag:
            k += 1
        flag = phone_labs.FLAG_SAID[p.flag]
        said = f"{flag} on the last {k:,} results, since {_on(b, clock, run[-k].t)}" if k > 1 else f"{flag} on {_on(b, clock, p.t)}"
        out.append({"s": s, "test": name, "p": p, "key": key, "said": said, "old": p.t < (draw or 0) - 2 * DAY_MS})
    for name, (s, x) in words.items():
        n, key = newest[name][1].t if name in newest else None, s.recorded in picks or name in picks
        was = next((o for o in out if o["test"] == name), None)
        if was and x.t > was["p"].t:
            was["old"] = False
        if n is not None and n > x.t or not (key or near(x.t)):
            continue
        if x.unknown:
            unsure.append((s.name, x.other))
        if x.flag:
            if was and x.t > was["p"].t:
                out.remove(was)
            out.append({"s": s, "test": name, "p": x, "key": key, "said": f"{phone_labs.FLAG_SAID[x.flag]} on {_on(b, clock, x.t)}", "old": False})
    out.sort(key=lambda o: (not o["key"], -len(o["s"].points)))
    notes = [f"{NONE_IN_NUMBERS + '; ' if rated and not out else ''}{phone_labs._not_judged(_expected_first(unsure))}."] if unsure else []
    if len(out) > LISTED:
        notes.append(f"{len(out) - LISTED:,} more in Labs.")
    if left := _left_out(ss, test, upto, newest, words, out):
        notes.append(left)
    odd = " or flagged on its report" if any(isinstance(o["p"], series.Text) or o["p"].flag == "flagged" for o in out) else ""

    def row(o):
        s, p = o["s"], o["p"]
        return {"id": ids[id(s)] + ("-words" if isinstance(p, series.Text) else ""), "key": s.key, "name": phone_labs._cut(s.name, phone_labs.NAME),
                "value": phone_labs._value(s, p, b.today), "said": o["said"] + (", not repeated since" if o["old"] else "")}
    return {"outside": [row(o) for o in out[:LISTED]], "outside_notes": notes,
            "outside_said": f"Outside its reference range{odd} at its latest result ({len(out):,})" if out else None}


def _left_out(ss, test, upto, newest, words, out):
    """ovLeftOut: how many labs the list leaves out are outside their range at their latest result, or flagged on their report."""
    had, listed = {(o["s"].recorded, o["s"].unit) for o in out}, {o["test"] for o in out}
    n, outside = 0, 0
    for s in ss:
        ps, name = upto[id(s)], test(s)
        # (not a unit's whose test has a later result in another, nor one whose latest is in words that are flagged)
        if not ps or (s.recorded, s.unit) in had or ps[-1].t < newest[name][1].t or \
                name in words and words[name][1].flag and words[name][1].t >= newest[name][1].t:
            continue
        flags = {p.flag for p in phone_labs._latest(ps)} - {None}
        n, outside = n + bool(flags), outside + bool(flags & {"low", "high"})
    k = n + sum(bool(x.flag) and name not in listed and not (name in newest and newest[name][1].t > x.t) for name, (_, x) in words.items())
    if not k:
        return None
    its, odd = "its" if k == 1 else "their", k > outside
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
        under = None
        if ss:
            head, under = _headline(db, pid, uid, b, clock, ss, draw, end)
        elif b.meds or coming:
            head = phone_labs.NO_LABS.removesuffix(".")
        elif held := _held(db, pid, b):
            head = f"The records here hold {held}"
        elif b.data.get("imports"):
            head = phone_labs.NO_LABS.removesuffix(".")
        else:
            head, under = EMPTY, EMPTY_UNDER
        return {"day": b.iso, "notices": [], "headline": head, "under": under, **_outside(b, clock, ss, cfg, draw, end), "doses": _doses(b),
                "new": _new(db, pid, uid, b), "next": coming, "backup": _backup(db, b)}
