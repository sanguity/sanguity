"""The phone app's Medications: what's taken now and what ended, today's doses, one medication's page, and a dose logged or
taken back, each said as the records page says it, so the phone's screens hold no rule (routes_phone_meds.py).

What's worked out already is used as it is: the medications (medications.py), what a schedule gives on a day and which
dose logged is which (med_log.scheduled, match, household.started), the counts (med_log.schedule_counts) and the supply
(supply.estimate). What only the page has is here, each named after the script it's from: since when (medications.js
medSince), the rows of today (medlog.js todayDoses), the words (meds.js, doserow.js, supply.js).
tests/test_phone_meds.py runs the page's own code beside it.

Today is the day in the person's own zone (the "dates.timeZone" setting, else this machine's, as the page falls back to the
browser's), and a schedule's times are wall-clock times: 8:00 is 8:00 when the clocks change and wherever the phone is. A dose
logged in another time zone was taken at one moment: that's its day and time here, and it counts for the nearest time (phone_zones.py).

A dose is named by its day, time, place among those at one time, a hash of what its row says, and medication, so its id
stays while the day and those words do: "2026-12-11T08:00.1.<said>.<medication>", or with no time "2026-12-11.<said>.<medication>".
One of a medication's own page ends in ".p", its Log a dose, which is no row's; or shown as yesterday's in ".y", that and
the doses still open. Only a ".y" is taken once its day is over, and that the day after. A medication is
named by a hash of its grouping key, which may hold any character: letters and digits only, safe in a path.

It says what a schedule gives and what was logged; never that a dose should be taken, or that one was missed.
"""
import bisect, decimal, hashlib, json, os, re
from datetime import date, datetime, timedelta, timezone

from . import activity, bidi, clock, db as dbm, household, med_log, med_reminders, medications, phone, phone_zones, plainwords, records, settings, steady, summary, supply, watch_store
from .plainwords import line, no_day, no_end, no_start

PAGE = 50   # logged doses, fills, listings or dose changes in one answer of a medication's page
MEDS = 100  # medications taken now, or ended, in one answer
NEW_DAY = "It's a new day since today's doses were shown: they're shown again, and nothing was logged."   # routes_meds.NEW_DAY
CHANGED = "The schedule changed since today's doses were shown: they're shown again, and nothing was logged."
LOGGED = "This dose is logged already."
AGAIN = "If another was taken, log it again."
NO_FILL = "Can't be counted: these records have no pharmacy fill."
UNDONE = "Undone: the dose is gone from the log."
NO_MED, NO_DOSE = "No such medication.", "No such dose in the log."
IDLE = "Its schedule gives no dose today, so nothing was logged. A dose taken all the same is logged from the medication's own page."
NOT_YET = "That time hasn't come yet."
EARLY = "That's before its scheduled time, {}."
AHEAD, AHEAD_SAID = 2 * 3600, "This dose is for {}. Did you take it now?"   # a dose further ahead than this is asked about before it's logged as taken
AS_TODAYS = " If it was after midnight, log it as today's."
WHEN = "Give the time it was, as HH:MM."
SEEN_MOST = 1000   # as routes_meds.Dose's

IDLES = ("Not today", "Paused")   # what a row says whose schedule gives no dose today (_idle)
UNSURE = (medications.SEVERAL, medications.DIRECTIONS, medications.BOTH, medications.LATER)   # as medications.js lists them

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_WALL = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
# a number and a unit of strength in a medication's name: "500 mg", "1,000 IU", "0.05%", not the "B12" or "Q10" of the name itself
_STRENGTH = re.compile(rf"(?:(?<![\w.,]){medications._DIGIT}+(?:[.,]{medications._DIGIT}+)*\s*-?\s*|{medications._DIGIT})"
                       rf"(?:%|\[iu\]|international\s+units?|(?:{'|'.join(w for w, (kind, _) in medications._UNITS.items() if kind in medications._STRENGTHS and w[0].isalpha())})(?![^\W\d_]|-\d))", re.I)
_HM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_ID = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(T[0-9]{2}:[0-9]{2}\.[0-9]{1,4})?\.([0-9a-f]{8}\.([0-9a-f]{16}))(\.[py])?")
_EPOCH = datetime(1970, 1, 1)
DAY = 86400
NTH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
FIELDS = (("name", "Name"), ("strength", "Strength"), ("dose", "Dose and instructions"), ("route", "Route"), ("start", "Started"),   # medmine.js MM_FIELDS
          ("stop", "Stopped"), ("reason", "Why it stopped"), ("status", "Status"), ("prescriber", "Prescribed by"), ("note", "Note"))
UNITS = {"tablet": ("tablet", "tablets"), "capsule": ("capsule", "capsules"), "puff": ("puff", "puffs"), "ml": ("ml", "ml"), "each": ("", "")}   # supply.js
ONES = {word + end: word for end, words in (("s", "tablet tab capsule cap pill puff spray drop dose unit lozenge sachet injection inhalation teaspoon tablespoon"), ("es", "patch"))
        for word in words.split()}   # units typed as more than one, {"tablets": "tablet"}


class Refused(Exception):
    """A dose that isn't logged or taken back: the status, what's said, and what else the answer holds."""
    def __init__(self, status, said, **more):
        super().__init__(said)
        self.status, self.said, self.more = status, said, more


# ---------------------------------------------------------------- times, dates and numbers as the page writes them

class _Dates:
    """dates.js, in one person's zone and date format. An instant is in seconds since 1970."""
    def __init__(self, zone, fmt):
        self.zone, self.fmt = zone, fmt

    def _offset(self, s):   # zOffset: one answer a quarter hour
        try:
            return int(datetime.fromtimestamp(s // 900 * 900, timezone.utc).astimezone(self.zone).utcoffset().total_seconds())
        except (OverflowError, ValueError, OSError):   # the first or last day there is
            return 0

    def instant(self, t):
        """zParse: a time with an offset is an instant, one without their wall clock, a day alone its noon; None for text
        that's no time."""
        if not isinstance(t, str):
            return None
        try:
            if _DAY.fullmatch(t):   # (a 30 February is 2 March to the browser)
                y, m, d = (int(x) for x in t.split("-"))
                if not 1 <= d <= 31:
                    return None
                at = datetime(y, m, 1, 12) + timedelta(days=d - 1)
            else:
                at = datetime.fromisoformat(t)
            if at.tzinfo:
                return int(at.timestamp())
        except (ValueError, OverflowError):
            return None
        w = int((at - _EPOCH).total_seconds())
        return w - self._offset(w - self._offset(w))   # zFromWall

    def wall(self, s):
        return _EPOCH + timedelta(seconds=s + self._offset(s))

    def day(self, s):
        return self.wall(s).date().isoformat()

    def date(self, s):
        """fmtD: "Nov 5, 2026", "5 Nov 2026" or "2026-11-05"."""
        x = self.wall(s)
        if self.fmt == "ymd":
            return x.date().isoformat()
        return f"{x.day} {x:%b} {x.year}" if self.fmt == "dmy" else plainwords.day_said(x)

    def on(self, day):
        """fmtD of a "YYYY-MM-DD"; the text itself where it names no day."""
        s = self.instant(str(day)[:10])
        return str(day) if s is None else self.date(s)

    def time(self, s):
        return _hm_said(f"{self.wall(s):%H:%M}")

    def both(self, s):   # fmtDT
        return self.date(s) + (" " if self.fmt == "ymd" else ", ") + self.time(s)


_hm_said = plainwords.time_said   # mrTime, fmtTime


def _num(n):
    """A number as JavaScript writes it: 2.0 is "2"."""
    return str(int(n)) if float(n).is_integer() else f"{decimal.Decimal(repr(n)):f}"


def _amount(a):
    """mrAmt, doseAmt: "2 tablets"; "1 tablet", though its unit was typed as "tablets"; "" with none."""
    if not a or a.get("amount") is None:
        return ""
    unit = line(a.get("unit"))
    return f"{_num(a['amount'])} {unit[:len(ONES.get(unit.lower(), unit))] if a['amount'] == 1 else unit}".strip()


def _n(k, one, many=None):
    return f"{k} {one if k == 1 else many or one + 's'}"


def _dots(*parts):
    return " · ".join(p for p in parts if p)


def _lines(v):
    """A note's words as line() has them, its own line breaks kept."""
    return "\n".join(line(x) for x in v.splitlines()).strip() if isinstance(v, str) else v


# ---------------------------------------------------------------- what the answers are made of

def ref(key):
    """What names a medication to the phone."""
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:16]


class _Book:
    """A profile's medications as the page loads them (meds.js medsLoad, medlog.js medLogLoad), at one moment. body: the
    records, when they aren't the ones served. The phone's reminders are made of it too (phone_reminders.py)."""
    def __init__(self, db, pid, uid, body=None):
        body = body or records.served(db, pid)
        self.data = steady.loads(body) if body else {}
        self.instant = clock.time()
        self.now = settings.local_now(db, uid)   # one moment: the day and the time a dose is logged at
        self.today = self.now.date()
        self.iso, self.hm = self.today.isoformat(), f"{self.now:%H:%M}"
        cfg = settings.effective(db, None, uid)
        zone = summary.time_zone(db, uid)
        self.zone_name = cfg["dates.timeZone"][0] or os.environ.get("TZ") or ""   # "" where the app doesn't know the phone's by name
        self.fmt = cfg["dates.format"][0] or ""
        self.dates = _Dates(zone, self.fmt)
        self.lines = self.data.get("reminders") or []
        self.events = {e.get("id"): e for e in self.data.get("events") or [] if isinstance(e, dict)}
        self.meds = [self._med(m) for m in self.data.get("medications") or [] if isinstance(m, dict) and m.get("key")]
        try:
            sent = med_log.phone_doses(watch_store.load(db, pid), zone or clock.HERE)
            self.sent_lacks = watch_store.lacks(pid)
        except watch_store.BAD:   # as supply.estimate: whatever a watch's file does, the reminders come
            sent, self.sent_lacks = [], True
        of = med_log.phone_med(self.data.get("medications"))
        self.sent = [{**d, "id": None, "med": of(d["name"], d["t"][:10]), "slot": None, "asneeded": False, "phone": True} for d in sent if d["name"]]
        self.take(self.data.get("doses") or [])

    def _med(self, m):
        spans = [{**s, "ts": self.dates.instant(s.get("from")), "te": self.dates.instant(s["to"]) if s.get("to") else None} for s in m.get("spans") or []]
        fills = []
        for f in m.get("fills") or []:
            at = self.dates.instant((self.events.get(f.get("id")) or {}).get("t"))   # the fill's own time, else its day
            fills.append({**f, "ts": self.dates.instant(f.get("t")) if at is None else at})
        return {**m, "called": called(m), "spans": [s for s in spans if s["ts"] is not None], "fills": [f for f in fills if f["ts"] is not None],
                "gaps": medications.gaps(m), "unlisted": bool(m.get("spans")) and medications.unlisted(medications.lead(m["spans"]))}

    def read(self, typed):
        """med_log.listing's doses, one logged in another time zone at its moment on the phone's clock, with what it counts for."""
        typed, of = phone_zones.read(typed, self.dates.zone, self.zone_name), {}
        for d in (*typed, *self.sent):
            of.setdefault(d["med"], []).append(d)
        phone_zones.stand([(of[m["key"]], self.lines_of(m, True), m) for m in self.meds if m["key"] in of], phone_zones.gives, self.today, self.dates.zone)
        return typed

    def match(self, sched, doses):
        """med_log.match, one logged in another time zone for the time it counts for."""
        return phone_zones.match(sched, doses, self.dates.zone)

    def take(self, typed):
        """The doses typed in as these: med_log.listing's."""
        typed = [d for d in self.read(typed) if d.get("status") in med_log.STATUSES and _WALL.fullmatch(d.get("t") or "")
                 and self.dates.instant(d["t"]) is not None]
        self.doses = {}
        for d in sorted([*typed, *self.sent], key=lambda d: d["t"]):
            self.doses.setdefault(d["med"], []).append(d)

    def med(self, name):
        return next((m for m in self.meds if ref(m["key"]) == name), None)

    def lines_of(self, m, paused=False):   # mrOf, mrAll
        return [r for r in self.lines if r.get("med") == m["key"] and (paused or not r.get("paused"))]


def called(m):
    """Its name on the screens: the person's own entry's with the strength they typed in, unless the name has that or a strength of its own."""
    name, typed = line(m.get("name")) or "A medication without a name", line(medications.typed_strength(m)) if m.get("own") else ""
    close = lambda t: "".join(t.split()).casefold()   # noqa: E731
    return f"{name} {typed}" if typed and not _STRENGTH.search(name) and not re.search(rf"(?<![\d.,]){re.escape(close(typed))}(?!\w)", close(name)) else name


def _title(m, s):
    """A listing's title, "" where it says no more than the name the medication has on the screens."""
    title = s.get("title")
    return "" if title == m["name"] or line(title) == m["called"] or m.get("own") and title == f"{m['name']} {medications.typed_strength(m)}" else line(title)


def _current(b, m):   # meds.js mrCurrent
    return medications.current(m, b.iso)


def _lead(m):   # medLead
    return medications.lead(m["spans"]) if m["spans"] else None


def _beside(b, m):   # medBeside: the other strengths, and other instructions listed together, listed as current
    return [s for s in m["spans"] if s is not _lead(m) and not s.get("twin") and medications.runs(s, b.iso)]


def _unsure(b, m):
    """medNote: what the records don't say of a current medication they list in more than one strength or set of directions, or None."""
    return medications.unsure(m, [_lead(m), *_beside(b, m)], b.iso) if _current(b, m) else None


# where a dose logged in another time zone counts, on the Overview once the zone has changed (phone_more.notices) and here (listing)
DOSES_SAID = "Doses you logged before count for the nearest time here, so check Today. Before a long trip, ask your doctor or pharmacist how to move your times."
# where some of what a watch or phone sent can't be read (watch_store.lacks), of the medications taken now
SENT_LACKS = "Some watch and phone data can't be read, so a dose logged on a watch may not show here, though it was taken."


def _unsure_said(b):
    """What the list says of the medications taken now that _unsure is of: each of its sentences once, with the names of one or two, else how many."""
    of = {}
    for m in b.meds:
        of.setdefault(_unsure(b, m), []).append(bidi.quoted(m["called"]))
    lacks = [SENT_LACKS] if b.sent_lacks and any(_current(b, m) for m in b.meds) else []
    whose = lambda names: names[0] if len(names) == 1 else f"each of {_and(names)}" if len(names) == 2 else f"{len(names):,} of these medications"   # noqa: E731
    return lacks + [f"For {whose(of[x])}, {x[0].lower()}{x[1:]}" for x in UNSURE if x in of]


def _todays(b, m):
    """mrToday: its lines whose doses Today lists (med_reminders.on_today)."""
    return med_reminders.on_today(m, b.lines_of(m), household.started(m, b.iso), b.iso)


def on_today(b, m):   # mrOnToday
    return household.started(m, b.iso) or bool(med_log.scheduled(_todays(b, m), b.today, m.get("stop"), m["gaps"], m.get("start"), m.get("ended"), m.get("ended_by")))


# ---------------------------------------------------------------- today's doses

def _shift(iso, n):
    return (date.fromisoformat(iso) + timedelta(days=n)).isoformat()


def _logged(b, d, slot=None):
    """A dose logged, in words (doserow.js logged): "Taken · 8:05 AM · 1 tablet"; slot: the other day's time it was for."""
    s = b.dates.instant(d["t"])
    day = b.dates.day(s)
    other = "" if slot is None else f"for yesterday's {_hm_said(slot[11:16])}" if slot[:10] < b.iso else f"for {_hm_said(slot[11:16])} tomorrow"
    said = _dots(med_log.LABEL[d["status"]], ("" if day >= b.iso else "yesterday " if "moment" not in d or day == _shift(b.iso, -1) else f"{b.dates.date(s)}, ") + b.dates.time(s) + d.get("there", ""), _amount(d), other)
    return {"id": d["id"], "state": d["status"], "logged_at": d["t"], "said": said + (f" · from {line(d['app'])}" if d.get("phone") else "")}


def logged_elsewhere(b):
    """Whether a dose of a schedule that goes on was logged in another time zone in the last day, or in the last week for one with doses
    on some days of it only."""
    for key, ds in b.doses.items():
        if not any("moment" in d for d in ds):
            continue
        lines = [r for r in b.lines if r.get("med") == key and r.get("times") and not r.get("paused") and not r.get("asneeded")
                 and (med_reminders.ends(r, next((m for m in b.meds if m["key"] == key), None))[0] or b.iso) >= b.iso]
        back = DAY * (1 if all(len(r.get("days") or ()) == 7 for r in lines) else 7)
        if lines and any("moment" in d and d["moment"] >= b.instant - back for d in ds):
            return True
    return False


def _ago(seconds):
    """"6 hours and 5 minutes ago"."""
    h, m = divmod(int(seconds) // 60, 60)
    return (" and ".join(filter(None, (h and _n(h, "hour"), m and _n(m, "minute")))) or "less than a minute") + " ago"


def _there_said(b, d, times, at):
    """What a row ticked by a dose logged in another time zone says of it, so nobody takes the tick for this time's own dose: "This is the dose you
    logged at 8:00 PM New York time on Dec 29, 2026."; and how long ago it was taken, where another time was about as near. None for any other
    dose. times: those of the days around; at: the row's."""
    if "moment" not in d:
        return None
    mine, how = phone_zones.persons(d), "marked skipped" if d["status"] == "skipped" else "logged"
    said = f"This is the dose {'you ' if mine else ''}{how} at {d['there'].strip(' ()')} on {b.dates.on(d['was'][:10])}."
    if d["status"] == "skipped" or d["moment"] > b.instant or not phone_zones.as_near(d["moment"], at, times, b.dates.zone):
        return said
    return f"{said} {'You took it' if mine else 'It was taken'} {_ago(b.instant - d['moment'])}."


def _before(b, far, times, at):
    """What an open row says of a dose logged in another time zone: the one after it for which it's reminded of no more (phone_zones.Elsewhere),
    else the last since the time before it, as its reminder names none. "You logged one at 6:00 PM (8:00 AM Tokyo time)."; None with none.
    far: the medication's doses as Elsewhere has them; times: those of the days around, in order."""
    k = bisect.bisect_left(times, at)
    d = far.after(at) or far.between(times[k - 1] if k else _shift(at[:10], -1) + at[10:], at)
    if d is None:
        return None
    day = d["t"][:10]
    on = "" if day == b.iso == at[:10] else " today" if day == b.iso else " yesterday" if day == _shift(b.iso, -1) else f" on {b.dates.on(day)}"
    return f"You {'marked one skipped' if d['status'] == 'skipped' else 'logged one'}{on} at {_hm_said(d['t'][11:16])}{d['there']}."


def _id(day, slot, said, m, end=""):
    """A dose's id: said, what its row said, so one tapped after the schedule, an amount or a name changed isn't it."""
    return f"{day}{slot}.{hashlib.sha256(said.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}.{ref(m['key'])}{end}"


def _ids(b, m, day):
    """The doses of it typed in on the day, as a list or page shows them."""
    return [d["id"] for d in b.doses.get(m["key"], []) if d["id"] is not None and d["t"][:10] == day]


def _matched(b, m, day):
    """(the doses its schedule gives on the day and those beside it, [("YYYY-MM-DDTHH:MM", amount)], the dose logged for each or
    None, those logged for none): a dose across midnight is the one it's nearest."""
    around = [date.fromisoformat(day) + timedelta(days=n) for n in (-1, 0, 1)]
    near, mine = {d.isoformat() for d in around}, _todays(b, m) if day == b.iso else b.lines_of(m)
    sched = [(f"{d.isoformat()}T{at}", a or {}) for d in around for at, a in med_log.scheduled(mine, d, m.get("stop"), m["gaps"], m.get("start"), m.get("ended"), m.get("ended_by"))]
    return sched, *b.match(sched, [d for d in b.doses.get(m["key"], []) if phone_zones.near(d, near)])


def _scheduled(b, m, day, page=False):
    """(the rows with a time its schedule gives on the day, in words, the doses logged that day that are none of theirs);
    page: as its own page's, for yesterday. The phone's reminders ask it which doses are logged (phone_reminders.py)."""
    sched, got, other = _matched(b, m, day)
    on = [(at[11:], a, d) for (at, a), d in zip(sched, got) if at[:10] == day]
    far, times = phone_zones.Elsewhere(b.doses.get(m["key"], []), b.dates.zone), [x for x, _ in sched]
    seen, nth, rows = _ids(b, m, day), {}, []
    for at, a, d in on:
        n = nth[at] = nth.get(at, 0) + 1
        of, amount = sum(1 for x in on if x[0] == at), _amount(a)
        what = f"{m['called']}, {amount + ' at ' if amount else ''}{_hm_said(at)}" + (f", {NTH[n - 1] if n <= len(NTH) else n} of {of}" if of > 1 else "") \
            + (", yesterday" if day < b.iso else "")
        was = _logged(b, d) if d else {"id": None, "state": None, "logged_at": None, "said": None}
        rows.append({"id": _id(day, f"T{at}.{n}", what, m, ".y" if page else ""), "key": ref(m["key"]), "name": m["called"], "at": at, "at_said": _hm_said(at),
                     "amount_said": amount or None, "state": was["state"], "logged_at": was["logged_at"], "said": was["said"], "logged_id": was["id"],
                     "there_said": _there_said(b, d, times, f"{day}T{at}") if d else None,
                     "before_said": None if d or not far.far else _before(b, far, times, f"{day}T{at}"),
                     "what": what, "seen": seen})
    also = [_logged(b, d) for d in other if d["t"][:10] == day] \
        + [_logged(b, d, at) for (at, _), d in zip(sched, got) if d and at[:10] != day and d["t"][:10] == day]
    return rows, also


def _idle(b, m):
    """meds.js mrIdle: what Today says of one whose schedule gives no dose today: "Paused" when all of it is, "Not today" with other
    days or a later start; None ("Any time") with no line, or all ended. A line saved in another zone is no different, as its
    times are the phone's own clock's here: on the page it can be due by that zone's day."""
    lines = [r for r in b.lines_of(m, paused=True) if (med_reminders.ends(r, m)[0] or b.iso) >= b.iso]
    return None if not lines else "Paused" if all(r.get("paused") for r in lines) else "Not today"


def _untimed(b, m, timed):
    """What its row of today with no time says and is: {"id", "at_said", "amount_said"}, and its As needed line; timed: whether
    its schedule gives a dose today."""
    need = household.started(m, b.iso) and household._as_needed(m, b.lines_of(m), b.iso) or None
    said = "As needed" if need else "Also" if timed else _idle(b, m) or "Any time"
    amount = need and _amount(need.get("dose")) or None
    return {"id": _id(b.iso, "", "\n".join((m["called"], said, amount or "")), m), "at_said": said, "amount_said": amount}, need


def _rows(b):
    """(the rows with a time, those with none) of today, as medlog.js todayDoses lists them: by time, then name, those whose
    schedule gives nothing today last, with nothing to do ("do_said" None)."""
    timed, rest = [], []
    for m in b.meds:
        if not on_today(b, m):
            continue
        rows, also = _scheduled(b, m, b.iso)
        timed += rows
        row, need = _untimed(b, m, bool(rows))
        if need or not rows or also:
            idle = row["at_said"] in IDLES
            do = None if idle else "Log a dose" if need else "Mark taken" if rows or not also \
                else "Log another dose" if any(x["state"] != "skipped" for x in also) else "Log a dose"
            rest.append((rows[-1]["at"] if rows else "~~" if idle else "~", {**row, "key": ref(m["key"]), "name": m["called"], "logged": also, "do_said": do, "seen": _ids(b, m, b.iso)}))
    return sorted(timed, key=lambda r: r["at"]), [r for _, r in sorted(rest, key=lambda x: x[0])]


def _week(b, meds):
    """medlog.js doseWeekSaid: this week's doses of the medications, of those their schedules gave so far."""
    monday = med_log.week_of(b.today)
    days = [monday + timedelta(days=i) for i in range(7)]
    lo, hi = days[0].isoformat(), days[-1].isoformat()
    with_times = [m for m in meds if any(not r.get("asneeded") for r in b.lines_of(m))]
    others = [d for m in meds if m not in with_times for d in b.doses.get(m["key"], []) if lo <= d["t"][:10] <= hi]
    if not with_times:
        return "This week: " + med_log.said(med_log.counts(others))
    n = {}
    for m in with_times:
        for k, v in med_log.schedule_counts(b.lines_of(m), [{**d, "t": d["stands"]} if d.get("stands") else d for d in b.doses.get(m["key"], [])], days, b.now, m.get("stop"), m["gaps"], m.get("start"), m.get("ended"), m.get("ended_by"), b.match).items():
            n[k] = n.get(k, 0) + v
    n["other"] += len(others)
    said = med_log.said_scheduled(n)
    return "This week: " + said if n["scheduled"] else said.replace("in this period", "this week", 1)


def _today(b):
    timed, rest = _rows(b)
    now = [m for m in b.meds if on_today(b, m)]
    return {"day": b.iso, "today": timed, "any_time": rest, "week_said": _week(b, now) if now else None}


# ---------------------------------------------------------------- a medication in words

def _since(b, m):
    """medications.js medSince: the listing running today and back through those it runs on from, no more than a day apart, one
    taken beside others to its own end; with none running, the day it starts. In whole days, so the hour the clocks change by
    counts for nothing."""
    s = m["spans"]
    begun = [i for i in range(len(s) - 1, -1, -1) if s[i]["from"] <= b.iso]
    i = next((i for i in begun if medications.runs(s[i], b.iso)), next((i for i in begun if not s[i].get("to") or s[i]["to"] >= b.iso), -1))
    if i < 0:
        return next((x for x in s if x["from"] > b.iso), s[-1])["ts"]
    noon = lambda ts: b.dates.wall(ts).toordinal()   # noqa: E731
    ts = s[i]["ts"]
    for x in reversed(s[:i]):
        end = b.dates.instant(x["until"]) if x.get("until") else None if x.get("still") else x["te"]
        ts = x["ts"] if end is None or noon(end) >= noon(ts) - 1 else ts
    return ts


def _since_said(b, m):   # medStarts; None with no such day
    ts = _since(b, m)
    return None if no_day(b.dates.day(ts)) else f"{'Since' if household.started(m, b.iso) else 'Starts'} {b.dates.date(ts)}"


def _listed(b, m):
    """medListed: its listing's words, the name apart, and each other strength, or other instructions listed together, the records
    list as current."""
    s, more = _lead(m), _beside(b, m)
    if s is None:
        return ""
    on = lambda x: "" if no_day(day := medications.listed_on(x)) else f" (listed {b.dates.on(day)})"   # noqa: E731
    if not more:
        later = m.get("later") and m["ended"] <= b.iso and _current(b, m)   # medLater
        return _dots(_title(m, s), line(s.get("dose"))) + (on(s) if later else "")
    first, *rest = [_dots(line(x.get("title")), line(x.get("dose"))) + on(x) for x in medications.newest_first([s, *more], m["spans"])]   # (each by its own title, the newest record's first)
    return f"{first}; also listed: {'; '.join(rest)}"


def _kept(m):   # medKept: never a claim denied or replaced
    return [f for f in m["fills"] if not f.get("void")]


def _last_fill(m):   # medLastFill
    return max(_kept(m), key=lambda f: f["ts"], default=None)


def _ended_said(b, m):   # medPastWhen
    kept = _kept(m)
    if m["spans"]:
        s = _lead(m)
        dated, first = _real_end(s), m["spans"][0]
        end = b.dates.on(dated) if dated else "listed as " + (line(s.get("status")) or "stopped").lower()
        begun = ("until " if dated else "") if no_day(first["from"]) else f"{b.dates.date(first['ts'])} – "
        return begun + end + (f" · Why it stopped: {line(s['reason'])}" if s.get("reason") else "")
    return f"pharmacy fills, {b.dates.date(kept[0]['ts'])} – {b.dates.date(_last_fill(m)['ts'])}" if kept else "no pharmacy fill in the records"


def _until(b, m):   # medTo
    now = int(clock.time())
    end = lambda s: b.dates.instant(s["until"]) if s.get("still") and s.get("until") else None if s.get("still") else s["te"]   # noqa: E731 - medEnd
    return max([e if (e := end(s)) is not None else max(s["ts"], now) for s in m["spans"]] + [f["ts"] for f in m["fills"]]
               + [f["ts"] + (f.get("supply") or 0) * DAY for f in _kept(m)], default=0)


def _found(b, m):
    """meds.js medFind: the medication in a sentence, from the records; None for the person's own entry where that says nothing but the day
    it began, which since_said has."""
    d, own, kept = b.dates.date, bool(m.get("own")), _kept(m)
    if not m["spans"]:
        out = ["No listing in the records"]
    else:
        first, last, undated = d(m["spans"][0]["ts"]), _lead(m), no_day(m["spans"][0]["from"])
        if no_end(last["from"]) and _current(b, m):   # (one that never begins says nothing of now)
            last = next((s for s in reversed(m["spans"]) if not no_end(s["from"])), last)
        end = m.get("stop") or last.get("until") or last.get("to")
        begun = ("No start date" if own else "Listed with no start in the records") if undated else f"{'From' if own else 'Listed from'} {first}"
        if _endless(last) or no_day(end) and not _real_end(last) and _current(b, m):
            if not undated:
                out = [f"{'From' if own else 'Listed since'} {first} with no end {'date' if own else 'in the records'}"]
            elif len(m["spans"]) > 1:   # (an earlier one may have its end)
                out = [f"{begun}, and now {'no end date' if own else 'with no end'}"]
            else:
                out = ["No start or end date" if own else "Listed with no start or end in the records"]
        elif no_day(end):   # (a stop is the day of the record that says so, where that one has another end)
            out = [begun + (f"; until {b.dates.on(real)}" if (real := _real_end(last)) else "; stopped, with no date given")]
        elif m.get("stop"):
            out = [f"{begun}; {'stops' if _current(b, m) else 'stopped'} {b.dates.on(m['stop'])}"]
        elif undated:
            out = [("Until " if own else "Listed until ") + d(last["te"])]
        else:
            out = [f"{begun} to {d(last['te'])}" if last["te"] is not None else f"Listed since {first}"]
    if m.get("changes"):
        out.append(_n(len(m["changes"]), "dose change"))
    if len(kept) == 1:
        out.append(f"1 pharmacy fill, on {d(kept[0]['ts'])}")
    elif kept:
        out.append(f"{len(kept)} pharmacy fills, " + ("" if m["spans"] else f"the first on {d(kept[0]['ts'])}, ") + f"the last on {d(_last_fill(m)['ts'])}")
    elif not own:
        out.append("no pharmacy fill in the records")
    if own and len(out) == 1 and m["spans"] and _lead(m).get("open") and _current(b, m) and _begun(b, m):
        return None
    return "; ".join(out) + "."


def _endless(s):
    """Whether a listing gives no end."""
    return bool(s.get("open") or s.get("still") and not s.get("until") or no_day(s.get("until") or s.get("to")) and not medications.says_over(s.get("status") or ""))


def _real_end(s):
    """The day a listing gives as its end, None with none."""
    end = s.get("until") or s.get("to")
    return None if not end or no_day(end) or end == s["from"] else end


def _begun(b, m):
    """Whether the day its page says it's taken since is the first day it's listed, which _found says."""
    return bool(m["spans"]) and b.dates.day(m["spans"][0]["ts"]) == b.dates.day(_since(b, m))


def _span_when(b, s):   # medSpanWhen
    d, undated = b.dates.date, no_day(s["from"])
    start = "until " if undated else f"{d(s['ts'])} – "
    if _endless(s):
        return "no start or end in the records" if undated else start + "no end in the records"
    if s.get("still"):
        return start + b.dates.on(s["until"])
    if s.get("stopped") and (s.get("to") == s["from"] or no_day(s.get("to"))):
        return ("" if undated else f"{d(s['ts'])} · ") + f"listed as {(line(s.get('status')) or 'stopped').lower()}, no {'start or ' if undated else ''}end date"
    return start + (d(s["te"]) if s["te"] is not None else "")


def _source(b, event_id):   # sources.js importName
    imp = (b.data.get("imports") or {}).get(str((b.events.get(event_id) or {}).get("imp"))) or {}
    return line(imp.get("name")) or line(imp.get("label"))


def _listings(b, m):
    out = []
    spans = [] if m.get("own") else m["spans"]
    if m.get("listed"):   # what the records say, beside the person's change
        spans = b._med({**m, "spans": m["listed"].get("spans") or [], "fills": []})["spans"]
    for s in spans:
        from_ = [line(x) for x in s.get("sources") or ()] or list(dict.fromkeys(x for x in (_source(b, i) for i in s.get("ids") or []) if x))
        out.append({"day": b.dates.day(s["ts"]), "said": _dots(_title(m, s), line(s.get("dose"))) or line(s.get("title")) or m["called"],
                    "when": _span_when(b, s), "under": _dots(line(s.get("status")), s.get("prescriber") and "Prescribed by " + line(s["prescriber"]), *from_) or None})
    return out


def _again(b, m):
    """medmine.js medMineSection: the times it was started again, each after the time before."""
    d = b.dates.date
    return [{"day": b.dates.day(s["ts"]), "said": f"{d(s['ts'])} – {'no end date' if s.get('open') or s['te'] is None or no_day(s['to']) else d(s['te'])}"
             + (f" · Why it stopped: {line(s['reason'])}" if s.get("reason") else "")} for s in m["spans"] if s.get("again")]


def _fills(b, m):
    out = []
    for f in sorted(m["fills"], key=lambda f: -f["ts"]):   # the newest first
        days = "Claim denied" if f.get("void") == "denied" else "Claim replaced" if f.get("void") == "replaced" else f"{f['supply']} days’ supply" if f.get("supply") else ""
        other = line(f.get("title")) if (f.get("title") or "").lower() != m["name"].lower() else None   # named only where it's named otherwise
        out.append({"day": b.dates.day(f["ts"]), "said": other or days or "Filled", "when": _dots(b.dates.date(f["ts"]), other and days), "under": line(f.get("pharmacy")) or None})
    return out


def _past(b, m, k):
    """medMineSection's past: whether a field of an entry or a change is of the time before, once it's started again: its status."""
    return k == "status" and household.started(m, b.iso) and any(s.get("again") for s in m["spans"])


def _facts(b, m):
    own, last = m.get("own") or {}, _lead(m) or {}
    changed = (m.get("change") or {}).get("reason")   # (_change says that one)
    out = [("Why it stopped", m.get("stop") and last.get("reason") != changed and last.get("reason")), ("RxNorm", ", ".join(m.get("rxnorm") or []))]
    out += [(label, own.get(k)) for k, label in FIELDS if k not in ("name", "start", "stop", "reason") and not _past(b, m, k)]
    return [{"label": label, "said": said} for label, said in ((label, _lines(said)) for label, said in out) if said]


def _change(b, m):
    """medmine.js: the person's change beside what the records list, or None."""
    row, was = m.get("change") or {}, m.get("listed") or {}
    said = lambda k, v: "None" if not v or k in ("start", "stop") and no_day(v) else b.dates.on(v) if k in ("start", "stop") else _lines(v)   # noqa: E731
    return [{"label": label, "said": said(k, row[k]), "listed": said(k, was.get(k))} for k, label in FIELDS if k in row and not _past(b, m, k)] or None


# ---------------------------------------------------------------- its schedule

def _and(xs):
    return "".join(xs) if len(xs) < 2 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _days_said(days):   # mrDays
    k = [d for d in med_reminders.DAYS if d in days]
    if len(k) == 7:
        return "every day"
    return "on weekdays" if k == list(med_reminders.DAYS[:5]) else "at weekends" if k == list(med_reminders.DAYS[5:]) \
        else "on " + _and([med_reminders.DAY_NAMES[d] for d in k])


def _line_said(r):
    """mrWhat: "2 tablets at 8:00 AM and 1 tablet at 8:00 PM every day"; "As needed, usually 2 puffs". Here, where some have an amount and some none, those
    are said to have none: "1 tablet at 8:00 AM, and 8:00 PM without an amount, every day"."""
    if r.get("asneeded"):
        usual = _amount(r.get("dose"))
        return "As needed" + (f", usually {usual}" if usual else "") + (" " + _days_said(r["days"]) if len(r["days"]) < 7 else "")
    at = {}
    for t, a in zip(r["times"], r["amounts"]):
        at.setdefault(t, []).append(_amount(a))
    every = [a for amounts in at.values() for a in amounts]
    if any(every) and not all(every):
        each = [_mixed(amounts, _hm_said(t)) for t, amounts in at.items()]
        return f"{', '.join(each[:-1])}{', and ' if each[1:] else ''}{each[-1]}, {_days_said(r['days'])}"
    each = [(f"{x} at " if (x := med_reminders.together(amounts)) else "") + _hm_said(t) for t, amounts in at.items()]
    return f"{_and(each)} {_days_said(r['days'])}"


def _mixed(amounts, at):
    """The doses at one time of a line where some have no amount: "1 tablet and a dose without an amount at 8:00 AM"."""
    given, n = [a for a in amounts if a], amounts.count("")
    if not given:
        return f"{'' if n == 1 else f'{n} doses at '}{at} without an amount"
    return med_reminders.together(given) + (f" and {'a dose' if n == 1 else f'{n} doses'} without an amount" if n else "") + f" at {at}"


def asleep(b, m, r):
    """mrAsleep: whether a line ended with one listing of its medication, another current still: it can be turned on again."""
    end, why = med_reminders.ends(r, m)
    return why == "stopped" and _current(b, m) and end != m.get("stop") and end < b.iso and not (r.get("until") and r["until"] <= b.iso)


def _paused(r):
    return f"Paused: not on Today{'' if r['asneeded'] or not r['on'] else ', and no reminders,'} until you resume it." \
        + ("" if r["asneeded"] or r["on"] else " Remind me is off.")


def _paused_said(b, m):
    """What the list says of a medication with a paused schedule, None with none: as its line says it (_line) where that's its only one, else how
    many of them. Reminders are spoken of only where one of those has them."""
    lines = [r for r in b.lines_of(m, paused=True) if _line(b, m, r)["state"] != "ended"]
    off = [r for r in lines if r["paused"]]
    if not off or len(lines) == 1:
        return _paused(off[0]) if off else None
    who, it = ("One of its schedules is", "it") if len(off) == 1 else (f"{len(off)} of its schedules are", "them")
    return f"{who} paused: not on Today{', and no reminders,' if any(r['on'] and not r['asneeded'] for r in off) else ''} until you resume {it}."


def _line(b, m, r):
    """One line, as meds.js mrSays and mrState say it, but for the calendar feed, which a phone hasn't, and for the zone it was
    saved in, which the page names when it's another: here its times are the phone's own clock's."""
    d, (end, why) = b.dates.on, med_reminders.ends(r, m)
    over, on = bool(end) and end < b.iso, "" if why == "stopped" and no_day(end) else f" {d(end)}" if end else ""   # (a stop with no date)
    if m.get("held") and not over:
        state, said = "ended", f"Not on Today while its status is {line(_lead(m)['status'])}"
    elif why == "stopped" and end == b.iso and med_reminders.stopped_at(m) is None and not _current(b, m):   # (its doses of today are on Today still)
        state, said = "ended", "Ends today: this medication stops today"
    elif why == "stopped" and not _current(b, m):
        state, said = "ended", f"Ended{on}: this medication stopped{' then' if on else ''}"
    elif asleep(b, m, r):
        state, said = "ended", f"Ended{on}: one listing of this medication stopped{' then' if on else ''}. It stays off until it’s turned on"
    elif over:
        state, said = "ended", f"Ended{on}"
    elif r["paused"]:
        state, said = "paused", _paused(r)
    elif r["asneeded"]:
        state, said = "asneeded", "Logged when taken: no reminders"
    else:
        state, said = ("remind", "Remind me on") if r["on"] else ("quiet", "Remind me off")
    return {"id": r["id"], "said": _line_said(r) + _days_counted(r, d, ", no end date", _with_it(b, m, r)),
            "state": state, "state_said": said, "remind": r["on"] if state in ("remind", "quiet") else None, "from_said": _filed(r) if r.get("filed") else None}


def _with_it(b, m, r):
    """" until Dec 10, 2026, when the medicine stops" of a line that ends with its medication, before any end of its own; "" for another, where that
    has no day, or while it's on hold. One that would begin only after it says so. It stops through that day: "stopped" is said from the next."""
    day, why = med_reminders.ends(r, m)
    if why != "stopped" or no_day(day) or day != m.get("stop") or m.get("held") and day >= b.iso:
        return ""
    stops, on = "stops" if day >= b.iso else "stopped", b.dates.on(day)
    return f", after the medicine {stops} on {on}" if r["from"] > day else f" until {on}, when the medicine {stops}"


def _days_counted(r, on, endless="", with_it=""):
    """", from Dec 1, 2026 until Mar 1, 2027" of a line, neither where there's none; endless: what's said for no end; with_it: _with_it's, in place of either.
    A line that starts in 9999 never does, and one that ended in the year 1 has: that's said."""
    start, end = r["from"], r.get("until")
    end = with_it or (f" until {on(end)}" if end and not no_end(end) else endless)
    return end if no_start(start) else f", from {on(start)}{end}"


def _schedule_said(b, m, damaged=False):
    """medications.js medReminds: a line that hasn't begun says from when, one with an end until when; None where it says "None".
    One that's paused is _paused_said's to say. In the order of time: those that count by today, then each by its first day.
    damaged: one of its lines can't be read, which is said with them."""
    lines = [(r, _line(b, m, r)["state"]) for r in b.lines_of(m, paused=True)]
    lines = sorted(((r, state) for r, state in lines if state != "ended"), key=lambda x: max(x[0]["from"], b.iso))
    if not lines:
        return LINE_DAMAGED[0].upper() + LINE_DAMAGED[1:] if damaged else None

    def counts(r):
        return (f" from {b.dates.on(r['from'])}" if r["from"] > b.iso else "") + (f" until {b.dates.on(r['until'])}" if med_reminders.ends(r, m)[1] == "until" and not no_end(r["until"]) else "")
    return "; ".join(_line_said(r) + counts(r) for r, _ in lines) + ("" if any(s == "remind" for _, s in lines) or all(s == "paused" for _, s in lines) else " · no reminders") + (f"; {LINE_DAMAGED}" if damaged else "")


# ---------------------------------------------------------------- its supply (supply.js)

def _left(n, unit):   # supplyAmount: whole, rounded down
    k, u = max(0, int(n or 0)), UNITS.get(unit, (line(unit),) * 2)
    return f"{k} {u[0] if k == 1 else u[1]}".strip()


def _ran_out(e):
    """Whether the count ended before today."""
    return bool(e["end"]) and e["days_left"] < 0


def _supply_short(b, e):
    """supplyCurrentSays: "about 5 days left", what ended before today said as past, or None with no end, turned off or ended; one counted from a fill's quantity says so."""
    if not e or e["off"] or e["ended"] or not e["end"]:
        return None
    if _ran_out(e):
        return f"by this count, ran out about {b.dates.on(e['end'])}"
    return f"about {_n(e['days_left'], 'day')} left" + (", by the schedule and the doses logged" if e["basis"] == "units" else "") if e["days_left"] >= 1 else f"counted to {b.dates.on(e['end'])}"


def _supply_from(b, e, row):   # supplyFrom
    f, by, on = e["fill"], ", by the schedule and the doses logged", b.dates.on
    if e["basis"] == "days" and f:
        said = f"from the {on(f['t'])} fill" + (f"'s {f['supply']}-day supply" if f["supply"]
                                                else f" and the usual {_num(row['usual_days'])}-day supply set for it" if row.get("usual_days") else "")
        return said + (f" plus {_n(e['carried'], 'day')} left from the fill before" if e.get("carried") else "")
    if e["basis"] == "units" and f:
        return (f"from {line(f['quantity'])} filled on {on(f['t'])}" if f["quantity"] else f"from the {on(f['t'])} fill and the usual quantity set for it") + by
    c = (row.get("counts") or [None])[-1] if e["basis"] == "count" else None
    return f"from the count of {_amount(c)} noted on {on(c['day'])}" + by if c else ""


def _supply_lines(b, e, row):
    """supplyDrawerSays: what the count says, where it's from, the other count, its notes."""
    on, words = b.dates.on, supply.WORDS
    if e["off"]:
        return ["Not counted: you chose not to count this one."]
    if e["basis"] == "none":
        why = e["why_none"] or ""
        if why == words["no_fill"]:
            return [NO_FILL]
        return [f"Not counted: {why[:1].lower() + why[1:]}."]
    n = e["days_left"]
    if e["ended"]:
        out = [words["ended"].replace("{day}", on(e["end"])) + "."]
    elif not e["end"]:
        out = [f"About {_left(e['left'], e['unit'])} left, by the doses logged."]
    elif _ran_out(e):
        out = [f"By this count it ran out about {on(e['end'])}, {_n(-n, 'day')} ago."]
    else:
        out = [f"By this count, enough until about {on(e['end'])}, {_n(n, 'day') + ' from now' if n else 'today'}."]
    if from_ := _supply_from(b, e, row):
        out.append(from_[0].upper() + from_[1:] + ".")
    o = e["other"]
    if o and o["basis"] == "days" and o["end"]:
        out.append(f"By the fills' days' supply: to {on(o['end'])}.")
    elif o and o["basis"] != "days" and o["left"] is not None:
        out.append(f"By the schedule and the doses logged: about {_left(o['left'], o['unit'])} left" + (f", to {on(o['end'])}" if o["end"] else "") + ".")
    for x in e["notes"]:
        if x["code"] == "dose_changed":
            out.append(f"{words['dose_changed'].replace('{day}', on(x['t']))} ({'the schedule' if x['by'] == 'schedule' else 'the records'}).")
        elif x["code"] == "units_other":
            out.append(words["units_other"] + ".")
    return out


def _low(e):
    """Whether it's running low: never what ran out, by the count."""
    return bool(e) and e["low"] and not e["off"] and not _ran_out(e)


# ---------------------------------------------------------------- the answers

def _part(rows, start, size=PAGE):
    """(size of the rows from start, where the next ones start or None)."""
    return rows[start:start + size], start + size if start + size < len(rows) else None


def _paged(rows, start):
    rows, after = _part(rows, start)
    return {"rows": rows, "next": after}


LINE_DAMAGED = "a line is damaged and can't be read"
DAMAGED = ("One line of a medication's schedule is damaged and can't be read. Its doses aren't on Today, nothing reminds you of them, "
           "and no supply counts them. Remove it, then set it again.",
           "{n} lines of your medications' schedules are damaged and can't be read. Their doses aren't on Today, nothing reminds you of them, "
           "and no supply counts them. Remove them, then set them again.")


def damaged(db, pid, b):
    """[{"id", "key"}] of the profile's schedule lines that can't be read (med_reminders.listing); key: ref() of the medication, or
    None where it isn't known or isn't listed."""
    lines, keys = [], {m["key"] for m in b.meds}
    med_reminders.listing(db, pid, damaged=lines)
    return [{"id": x["id"], "key": ref(x["med"]) if x["med"] in keys else None} for x in lines]


def _damaged_said(lines):
    """The answer's "damaged" (routes_phone_meds.py); the Overview's too."""
    return {"said": DAMAGED[len(lines) > 1].format(n=len(lines)), "lines": lines} if lines else None


def listing(db, pid, uid, now=0, ended=0):
    """Profile pid's Medications as person uid sees them; now, ended: where to start in those (now_next, ended_next);
    ended_n: how many ended in all; doses_said: where a dose logged elsewhere of late counts; unsure_said: what the records don't say of some taken now, and of which (_unsure_said). Today's doses are never
    cut. Whether they may is the caller's to check (main.need)."""
    b = _Book(db, pid, uid)
    est = supply.estimate(db, pid, b.today) if any(_current(b, m) for m in b.meds) else {}
    current, now_next = _part([m for m in b.meds if _current(b, m)], now, MEDS)
    lost = damaged(db, pid, b)
    of = {x["key"] for x in lost}
    past = sorted((m for m in b.meds if not _current(b, m)), key=lambda m: -_until(b, m))
    over, ended_next = _part(past, ended, MEDS)
    return {**_today(b), "now": [
        {"key": ref(m["key"]), "name": m["called"], "under": _dots(_listed(b, m), _since_said(b, m)), "schedule_said": _schedule_said(b, m, ref(m["key"]) in of),
         "supply_said": _supply_short(b, est.get(m["key"])), "low_said": supply.WORDS["running_low"] if _low(est.get(m["key"])) else None, "paused_said": _paused_said(b, m)} for m in current],
        "now_next": now_next, "ended": [{"key": ref(m["key"]), "name": m["called"], "under": _ended_said(b, m)} for m in over], "ended_next": ended_next,
        "ended_n": len(past), "doses_said": DOSES_SAID if logged_elsewhere(b) else None, "unsure_said": _unsure_said(b), "damaged": _damaged_said(lost)}


def _filed(x):
    """Where a dose or a schedule line that came in a file is from: whom the file names isn't said to be the person."""
    by = x.get("by")
    return "From a file" + (f", by {bidi.quoted(by)}" if by and by != phone.PERSON else "")


def _log_rows(b, m, after):
    """PAGE of its logged doses, newest first, those before the time after; all of one minute on one page, so none is lost
    or shown twice."""
    all_ = [d for d in reversed(b.doses.get(m["key"], [])) if not after or d["t"] < after]
    n = PAGE
    while n < len(all_) and all_[n]["t"] == all_[n - 1]["t"]:
        n += 1
    rows = []
    for d in all_[:n]:
        slot = f"scheduled at {_hm_said(d['slot'])}" + (f" {phone_zones.place(d['tz'])}" if "moment" in d else "") if d.get("slot") else ""
        by = f"From {line(d['app'])}" if d.get("phone") else _filed(d) if d.get("filed") else "" if d.get("by") == phone.PERSON else f"Logged by {line(d.get('by')) or 'someone'}"
        said = _dots(by, slot)
        rows.append({"id": d["id"], "state": d["status"], "logged_at": d["t"], "said": _dots(med_log.LABEL[d["status"]], b.dates.both(b.dates.instant(d["t"])) + d.get("there", ""), _amount(d)),
                     "from_said": said[:1].upper() + said[1:] or None, "note": _lines(d.get("note")) or None})
    return {"rows": rows, "next": all_[n - 1]["t"] if n < len(all_) else None}


def _to_log(b, m, day):
    """What its page's Log a dose logs on the day, with the doses of that day it shows."""
    return {"day": day, "id": _id(day, "", m["called"], m, ".y" if day < b.iso else ".p"), "seen": _ids(b, m, day)}


def one(db, pid, uid, name, after=None, listings=0, changes=0, fills=0):
    """The page of the medication ref names, or None; after, listings, changes, fills: the "next" of its logged doses, and of
    each of those, for the ones that follow."""
    b = _Book(db, pid, uid)
    m = b.med(name)
    if m is None:
        return None
    from . import phone_taking   # (as in phone_more)
    return {**_one(b, m, supply.estimate(db, pid, b.today) if _current(b, m) else {}, after, listings, changes, fills, damaged(db, pid, b)),
            "taking": phone_taking.form(db, pid, b, m)}


def sound(db, pid, uid):
    """Builds every medication's page: raises what one can't be built for (phone_try.py)."""
    b = _Book(db, pid, uid)
    left = supply.estimate(db, pid, b.today) if any(_current(b, m) for m in b.meds) else {}
    for m in b.meds:
        _one(b, m, left)


def _one(b, m, left, after=None, listings=0, changes=0, fills=0, lost=()):
    """one()'s, of the medication m of the book b. left: supply.estimate's; lost: damaged()'s."""
    est = left.get(m["key"]) if _current(b, m) else None
    row = next((r for r in b.data.get("supply") or [] if r.get("med") == m["key"]), None) or {}
    if est and m.get("own") and not m["fills"] and est["basis"] == "none" and not row.get("counts"):   # (one's own that no pharmacy filled: nothing to count, or to say)
        est = None
    lines, of_it = b.lines_of(m, paused=True), b.doses.get(m["key"], [])
    log = {"week_said": _week(b, [m]) if of_it or any(not r["asneeded"] and not r["paused"] for r in lines) else None, **_log_rows(b, m, after)}
    if _current(b, m):   # a dose of it logged from its page: today's, or yesterday's, whose doses still open are named too
        log["dose"], before = _to_log(b, m, b.iso), _shift(b.iso, -1)
        if household.started(m, before):
            log["yesterday"] = {**_to_log(b, m, before), "open": [{k: r[k] for k in ("id", "at", "at_said", "amount_said", "what", "seen", "before_said")}
                                                                  for r in _scheduled(b, m, before, True)[0] if not r["state"]]}
    return {"key": ref(m["key"]), "name": m["called"], "kind_said": "Your own entry" if m.get("own") else "Medication history", "current": _current(b, m),
            "dose_said": _listed(b, m) or None, "unsure_said": " ".join(filter(None, (b.sent_lacks and _current(b, m) and SENT_LACKS, _unsure(b, m)))) or None, "found": (found := _found(b, m)),
            "since_said": _since_said(b, m) if _current(b, m) and not (found and _begun(b, m) and household.started(m, b.iso)) else None,   # (each day once)
            "facts": _facts(b, m), "change": _change(b, m), "again": _again(b, m), "listings": _paged(_listings(b, m), listings),
            "changes": _paged([{"day": c["t"], "said": f"{line(c['from'])} → {line(c['to'])}", "when": b.dates.on(c["t"])} for c in m.get("changes") or []], changes),
            "fills": _paged(_fills(b, m), fills), "schedule": [_line(b, m, r) for r in lines],
            "supply": None if est is None else {"lines": _supply_lines(b, est, row), "low_said": supply.WORDS["running_low"] if _low(est) else None,
                                                "counts": [f"{_amount(c)} left on {b.dates.on(c['day'])}" for c in reversed(row.get("counts") or [])]},
            "log": log, "damaged": _damaged_said([x for x in lost if x["key"] in (ref(m["key"]), None)])}


# ---------------------------------------------------------------- a dose logged, and taken back

def _come(b, t):
    """Whether the wall-clock time t has come: by the clock on the wall, or, the night an hour comes twice, its first time."""
    return t <= f"{b.iso}T{b.hm}" or datetime.fromisoformat(t).replace(tzinfo=b.dates.zone).timestamp() <= b.instant


def _given(a):
    """A schedule line's amount as a dose logged from it has it: none for 0, which an older export may hold of a small one."""
    return {"amount": a.get("amount") or None, "unit": "" if a.get("amount") == 0 else a.get("unit") or ""}


def _asked(b, dose, state, at, seen):
    """(its medication, its row or None for one with no time, the dose to log) of what the phone sent. The day is the id's
    own: today, or yesterday if a medication's page showed it as that (".y"). One shown as today's is taken on no other day:
    after midnight 00:05 would be logged a day early. A time is on the id's day, and never one still to come."""
    x = _ID.fullmatch(dose) if isinstance(dose, str) else None
    if x is None:
        raise Refused(404, NO_DOSE)
    day, slot, _, name, page = x.groups()
    if state not in med_log.STATUSES:
        raise Refused(400, "A dose is taken, taken late or skipped.")
    if at is not None and not (isinstance(at, str) and _HM.fullmatch(at)):
        raise Refused(400, "Give the time as HH:MM.")
    if seen is not None and not (isinstance(seen, list) and len(seen) <= SEEN_MOST and all(type(i) is int for i in seen)):
        raise Refused(400, "Send the doses shown as today's list gave them.")
    if day != b.iso and not (page == ".y" and day == _shift(b.iso, -1)):   # a day's list tapped after that day ended, or its page's Log a dose
        raise Refused(409, NEW_DAY, **_today(b))
    m = b.med(name)
    if m is None or not (_current(b, m) or on_today(b, m)):   # (stopped since the list was shown)
        raise Refused(404, NO_MED, **_today(b))
    if at and not _come(b, f"{day}T{at}"):
        raise Refused(400, NOT_YET)
    rows, before = _scheduled(b, m, day, bool(page))[0], day < b.iso
    if slot:
        row = next((r for r in rows if r["id"] == dose), None)
        if row is None:
            raise Refused(409, CHANGED, **_today(b))
        if at and state == "late" and at < row["at"]:   # after midnight it's on the day after: the id's would be a day early
            raise Refused(400, EARLY.format(row["at_said"]) + (AS_TODAYS if before else ""))
        if before:   # taken, or skipped, at its own time
            if not at and state == "late":
                raise Refused(400, WHEN)
            t = at or row["at"]
        else:        # doserow.js log: Taken is at the dose's own time once that has come, anything else now
            t = at or (row["at"] if state == "taken" and row["at"] < b.hm else b.hm)
        sched = med_log.scheduled(b.lines_of(m), date.fromisoformat(day), m.get("stop"), m["gaps"], m.get("start"), m.get("ended"), m.get("ended_by"))
        a = [a for hm, a in sched if hm == row["at"]][int(slot.split(".")[1]) - 1] or {}
        return m, row, {"t": f"{day}T{t}", "slot": row["at"], "asneeded": False, **_given(a)}
    row, need = ({"id": _to_log(b, m, day)["id"]}, None) if page else _untimed(b, m, bool(rows))   # medlog.js doseForm(m, null): As needed only from its row
    if row["id"] != dose and (not page or row["id"][:-1] != dose[:-1]) or not page and not on_today(b, m):
        raise Refused(409, CHANGED, **_today(b))
    if not page and row["at_said"] in IDLES:
        raise Refused(409, IDLE, **_today(b))
    if (before or page == ".y") and not at:   # (shown as yesterday's: in a zone further east, it can be today by now)
        raise Refused(400, WHEN)
    usual = need and need.get("dose") or {}
    return m, None, {"t": f"{day}T{at or b.hm}", "slot": None, "asneeded": bool(need), **_given(usual)}


def _zone(b):
    """The phone's zone by name, as a line or a dose set here keeps it; "" where the app doesn't know one."""
    try:
        return settings.time_zone(b.zone_name)
    except settings.SettingError:   # a name this system hasn't: none, and its times are the phone's clock all the same
        return ""


def _between(b, m, row, dose, day, seen):
    """The doses of the medication logged that day that the phone doesn't say it showed. With seen left out it's asked of
    those at the same time only, or on the row with no time, or from its page of all that day's: logged by a tap whose
    answer never came."""
    mine = [d for d in b.doses.get(m["key"], []) if d["id"] is not None and d["t"][:10] == day]
    if seen is not None:
        return [d for d in mine if d["id"] not in seen]
    if row is None and dose.endswith((".p", ".y")):
        return mine
    rows, also = _scheduled(b, m, day)
    here = {r["logged_id"] for r in rows if r["at"] == row["at"]} if row else {x["id"] for x in also}
    return [d for d in mine if d["id"] in here]


def _ahead(b, row, state, at):
    """Whether a row of today is marked taken, with no time given, hours before the moment it's for (AHEAD), by the clock here: this evening's for this morning's."""
    return bool(row) and state == "taken" and at is None and phone_zones._moment(f"{b.iso}T{row['at']}", b.dates.zone) - b.instant > AHEAD


def log(db, pid, s, ip, dose, state, at=None, seen=None, early=None):
    """A dose logged by session s's person: the new today, with what was done said and the id that takes it back (undo).
    One logged already, or beside others the phone didn't show, isn't logged: Refused 409, with the new today
    and those doses. Nor is one hours ahead (_ahead), till the person says that it was taken now: early True."""
    b = _Book(db, pid, s["id"])
    m, row, d = _asked(b, dose, state, at, seen)
    day = d["t"][:10]
    try:
        d = med_log.check(db, pid, m["key"], d["t"], state, None, d["slot"], b.today, None, {"amount": d["amount"], "unit": d["unit"]}, d["asneeded"])
    except med_log.DoseError as e:
        raise Refused(400, str(e)) from None
    if z := _zone(b):   # its time is on the phone's own clock, whatever zone its line was saved in
        d["tz"] = z
    with dbm.transaction(db):   # what's there is asked in the transaction that adds it, so of two taps at once one is logged
        b.take(med_log.listing(db, pid))
        if row:
            row = next(r for r in _scheduled(b, m, day, dose.endswith(".y"))[0] if r["id"] == dose)
        if row and row["state"]:
            there = [{"id": row["logged_id"], "state": row["state"], "logged_at": row["logged_at"], "said": row["said"]}]
            raise Refused(409, LOGGED, doses=there, **_today(b))
        if new := _between(b, m, row, dose, day, seen):
            said = med_log.said_unseen([{**x, "by": None if x.get("by") == phone.PERSON else x.get("by")} for x in new], b.today, b.fmt)[0]
            raise Refused(409, f"{said} {AGAIN}", doses=[_logged(b, x) for x in new], **_today(b))
        if early is not True and not dose.endswith(".y") and _ahead(b, row, state, at):
            raise Refused(409, AHEAD_SAID.format(row["at_said"]), early=True, **_today(b))
        did = med_log.add(db, pid, s, d)
        activity.log(db, "medication", s, pid, med_log.log_detail("add", d), ip)
    b.take(med_log.listing(db, pid))
    when = f" for {_hm_said(at)} on {b.dates.on(day)} ({'yesterday' if day < b.iso else 'today'})" if at else ""   # a time given by hand is said
    return {**_today(b), "logged_id": did, "logged_said": f"Logged{when}. {med_log.LABEL[state]}: {row['what'] if row else m['called'] + (', yesterday' if day < b.iso else '')}."}


def undo(db, pid, s, ip, did):
    """The logged dose did taken out of the log: the new today."""
    with dbm.transaction(db):
        was = med_log.remove(db, pid, did)
        if was is None:
            raise Refused(404, NO_DOSE)
        activity.log(db, "medication", s, pid, med_log.log_detail("delete", was), ip)
    return {**_today(_Book(db, pid, s["id"])), "logged_said": UNDONE}
