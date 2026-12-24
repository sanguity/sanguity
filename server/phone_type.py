"""Results and a visit typed in on the phone (phone mode only; its routes are routes_phone_type.py's): what was typed is said
back in words before anything is saved, as it will be kept. routes_manual.py reads it and saves it, as it does for the web
page's Type them in: the same records, ranges and flags. This refuses more than that does, as nobody may see its notes:
a comma in a number (it could be a decimal comma or thousands), a day or time that hasn't come yet, a day not sent as ISO.

  form(db, pid, uid)                  -> {"today", "yours": [{"name", "unit", "hint"}], "labs", "units"}
  typed(db, pid, who, body, ip)       -> (the answer below, whether it was saved). Raises Refused

  {"problems": [{"row", "field", "said"}], "said", "asks", "already", "button", "can_save", "seen", "import"}

"yours": the labs Labs lists, under the names it has for them, the latest first; "unit" and "hint" as the last report gave
them. A name typed as one of them goes in that lab, whatever else it could mean (_lab_of).
"said": the day first, then a line a result that would be saved, or the visit's. Each is made from what's read of it, never
from what was sent, and by the engine's own rules (series._judged: the person's own range where the report gives none).
"asks": as the review's (phone_review.py), an id made from what's asked, so an answer never counts for another question; one
to a question that isn't asked any more is passed over.
"already": which of them are here already. They're left out unless their ask, "already:...", is answered "again".

A time of exactly 12:00 is kept, and so said, as no time: that's how every result with its day alone is kept.
"""
import collections, datetime, hashlib, json, re

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from . import crossmatch, phone_labs, phone_review, ranges, records, routes_manual, series, settings, units
from .importers import _payments, common

ROWS = 100                 # results at once
MOST = {"test": phone_labs.NAME, "value": 60, "unit": 30, "low": 20, "high": 20, "lab": 120, "title": 300, "who": 300, "where": 300,
        "dx": 4000, "note": 4000}   # characters (routes_manual.Row's, manual_items' SHORT and LONG)
NEW_NAME = 120             # characters of the name of a lab that isn't here yet (routes_manual.Row's)
FAR = 5                    # times the last result, or a fifth of it: said beside the last one
ROW, VISIT = ("test", "value", "unit", "low", "high"), ("title", "who", "where", "dx", "note")
DAYS = "Mon Tue Wed Thu Fri Sat Sun".split()
# units printed on reports, each read by the engine as it's written here (tests/test_phone_type.py)
UNITS = ("mg/dL", "g/dL", "g/L", "mg/L", "µg/dL", "µg/L", "ng/mL", "ng/dL", "pg/mL", "mmol/L", "µmol/L", "nmol/L", "pmol/L", "mEq/L", "U/L", "IU/L",
         "IU/mL", "mIU/L", "µIU/mL", "mIU/mL", "%", "K/µL", "10^3/µL", "10^6/µL", "10^9/L", "10^12/L", "cells/µL", "fL", "pg", "mL/min/1.73 m2", "mg/g", "sec",
         "mm/h", "copies/mL")

UNREAD = "What was typed couldn't be read. Type it again."
TOO_MANY = f"That's more than {ROWS} results. Save the first {ROWS}, then type the rest."
MARKED = "Look at what's marked first. Nothing was saved."
NOTHING = "There's nothing to save yet."
CHANGED = "Your records changed just now, so what would be saved did too. Read it again, then save. Nothing was saved."
NO_DAY, NOT_A_DAY = "Choose the day.", "Choose the day again."
AHEAD = "This day hasn't come yet. Check the day, the month and the year."
NOT_A_TIME, TIME_AHEAD = "Write the time like 08:30.", "This time hasn't come yet."
NO_TEST, NO_VALUE = "Write the name of the test.", "Write the result."
NOT_A_NUMBER, NO_LIMIT = "This can't be read as a number. Write it like 11.4.", "Write this as a number, like 11.7."
TURNED = "The low end of the range is above its high end."
NO_VISIT = "Write what the visit was for, or who it was with."
NEW_LAB = "A new name: check that it's written right."
IN_WORDS = "given in words, so not judged"
FIELD_NAME = {"test": "name", "value": "result", "low": "low end", "high": "high end", "who": "name", "dx": "diagnosis"}


class Refused(Exception):
    """Nothing was saved: the status, why (detail), and the answer as it is now ({} where what was sent can't be read)."""
    def __init__(self, status, detail, answer=None):
        super().__init__(detail)
        self.status, self.detail, self.answer = status, detail, answer or {}


# ---------------------------------------------------------------- what was sent

def _text(sent, field):
    """A field as sent, one plain line (a visit's diagnosis and note keep their lines)."""
    v = sent.get(field)
    if v is not None and not isinstance(v, str):
        raise Refused(400, UNREAD)
    v = v or ""
    if field in ("dx", "note"):
        return "\n".join(_payments.clean(x, len(x)) for x in v[:MOST[field] * 4].splitlines()).strip()
    return _payments.clean(v[:2000], 2000)


def _fields(sent, names):
    return {f: _text(sent, f) for f in names}


def _too_long(values):
    return {f: f"This {FIELD_NAME.get(f, f)} is too long: {MOST[f]:,} characters at most." for f, v in values.items() if len(v) > MOST[f]}


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)", re.ASCII)


def _when(day, time, now):
    """(the day and time as ISO, [(field, what's wrong)]). now: the person's own."""
    if not _ISO_DAY.fullmatch(day):
        return None, [("day", NOT_A_DAY if day else NO_DAY)]
    try:
        d = datetime.date.fromisoformat(day)
    except ValueError:
        return None, [("day", NOT_A_DAY)]
    if d > now.date():
        return None, [("day", AHEAD)]
    if d.year < 1900:
        return None, [("day", NOT_A_DAY)]
    m = _CLOCK.fullmatch(time)
    if time and not m:
        return None, [("time", NOT_A_TIME)]
    at = f"{int(m[1]):02d}:{m[2]}" if m else ""
    if at and d == now.date() and at > now.strftime("%H:%M"):
        return None, [("time", TIME_AHEAD)]
    return (day, at), []


_COMMA = re.compile(r"[-+]?[\d.]*\s*,\s*\d[\d.,]*", re.ASCII)
_ALMOST = re.compile(r"(?=.*\d)[-+<>=≤≥]*[\dOoIl\s.·٫'’]+", re.ASCII)   # "1O.2", "11 4", "11..4": a number written wrong, never a word


def _comma_said(text):
    """How to write a number with a comma in it, or None for a text with none."""
    m = _COMMA.search(text)
    if not m:
        return None
    n = re.sub(r"\s", "", m[0])
    if re.fullmatch(r"[-+]?[1-9]\d{0,2}(,\d{3})+(\.\d+)?", n):   # in thousands, or a decimal comma where there's one alone
        either = f", or {n.replace(',', '.')} with a point" if n.count(",") == 1 and "." not in n else ""
        return f"Write it without the comma: {n.replace(',', '')}{either}."
    if n.count(",") == 1 and "." not in n:
        whole, part = n.split(",")
        return f"Write it with a point, not a comma: {whole if re.search('[0-9]', whole) else whole + '0'}.{part}."
    return NOT_A_NUMBER


def _row_problems(r, got):
    """[(field, what's wrong)] of a row's fields r. got: csv_labs.read_row's of it, None where it can't be read."""
    bad = _too_long(r)
    for f, why in (("test", NO_TEST), ("value", NO_VALUE)):
        if not r[f]:
            bad[f] = why
    if "value" not in bad:
        why = _comma_said(r["value"])
        if why is None and got and got["x"] is None and (_ALMOST.fullmatch(r["value"]) or any(part == "value" for part, _ in got["unread"])):
            why = NOT_A_NUMBER
        if why:
            bad["value"] = why
    ends = {f: common.number_text(r[f], False) for f in ("low", "high")}
    for f, x in ends.items():
        if r[f] and f not in bad and (why := _comma_said(r[f]) or (NO_LIMIT if x is None else None)):
            bad[f] = why
    if not {"low", "high"} & bad.keys() and None not in ends.values() and ends["low"] > ends["high"]:
        bad["low"] = TURNED
    return [(f, bad[f]) for f in ROW if f in bad]


# ---------------------------------------------------------------- the person's labs

def _fold(name):
    return _payments.clean(str(name), 1000).casefold()


class _Labs:
    """The labs Labs lists (series.ready), with their results as their reports gave them."""

    def __init__(self, db, pid, uid):
        self.today, self.cfg = settings.local_now(db, uid).date(), settings.merged(db, pid, uid)
        self.ready = series.ready(db, pid, self.today, uid)
        self.rcfg, self.nick = ranges.config(self.cfg), self.cfg.get("labNicknames") or {}
        page = records.page(db, pid) if self.ready else None
        self.page = json.loads(page[0]) if page else {}
        self.raw = self.page.get("labs") or []   # (series.copies names them by their places)
        self.shown, self.recorded = collections.defaultdict(list), collections.defaultdict(list)
        for s in self.ready:
            self.shown[_fold(phone_labs._cut(s.name, phone_labs.NAME))].append(s)
            self.recorded[s.recorded].append(s)

    def last(self, s):
        """(series s's latest result up to today, as phone_labs has it, its lab in the records, its point there or None for one in words)."""
        now = [p for p in s.points if not phone_labs._ahead(p, self.today)]
        if not now:
            return None, None, None
        p = now[-1]
        i, n = p.copies[0]
        return p, self.raw[i], self.raw[i]["pts"][n]

    def at(self, s):
        """When series s was last measured, to list the latest first."""
        every = [*s.points, *s.texts]
        return max((p.t for p in every if not phone_labs._ahead(p, self.today)), default=min(p.t for p in every) - 10 ** 15)

    def find(self, name):
        """[the series Labs shows under name], those written just so first, else those the records have under it."""
        some = self.shown.get(_fold(name)) or [s for r, ss in self.recorded.items() if _fold(r) == _fold(name) for s in ss]
        return [s for s in some if s.name == name] or some

    def name(self, recorded, new):
        """The name Labs has for the lab recorded so once it's saved. new: those of this save."""
        if recorded in self.recorded:
            return self.recorded[recorded][0].name
        return common.display_name(recorded, self.nick, common.lab_names([*self.recorded, *new]))


def _known():
    """{the name Sanguity shows for a lab it knows, folded: the lab}."""
    return {_fold(common.lab_display(n) or n): n for n in common.lab_defs()}


def _factor(test, unit, to):
    """What turns a value in unit into one in to, None where nothing does; 1 where either isn't said."""
    return units.lab_factor(common.canonical_lab(test) or test, unit, to) if unit.strip() and to.strip() else 1


def _performed(db, pid, labs, lasts):
    """{a series' key: the laboratory its last result says did it}. lasts: [(key, its lab in the records, its point)]."""
    days = {(s.get("imp"), str(p[0])[:10]) for _, s, p in lasts}
    events = [e for e in labs.page.get("events") or [] if e.get("k") == "labitem" and (e.get("imp"), str(e.get("t"))[:10]) in days]
    got = records.details(db, pid, [e["id"] for e in events]) if events else None
    details = json.loads(got[0])["details"] if got else {}
    rows, out = crossmatch._rows({"events": events, "details": details}), {}
    for key, s, p in lasts:
        for i, _ in crossmatch._at(rows, s, p):
            if lab := phone_review.line(details[str(i)].get("lab"), 60):
                out[key] = lab
    return out


def form(db, pid, uid):
    """The answer for a form that's opened, as the module says."""
    labs = _Labs(db, pid, uid)
    order = sorted(labs.ready, key=labs.at, reverse=True)
    lasts = {s.key: labs.last(s) for s in order}
    by = _performed(db, pid, labs, [(k, s, p) for k, (_, s, p) in lasts.items() if p])
    yours, had = [], set()
    for s in order:
        name = phone_labs._cut(s.name, phone_labs.NAME)
        if _fold(name) in had:   # (two labs of one name: which is asked once it's typed)
            continue
        had.add(_fold(name))
        _, lab, p = lasts[s.key]
        unit = str((lab or labs.raw[s.labs[0]]).get("unit") or "").strip()
        of = series._range_words(series._judged(lab, p, {})) if p else None
        what = " ".join(x for x in (of, units.said(phone_review.line(unit, 40)) if unit else "") if x)
        yours.append({"name": name, "unit": unit, "hint": f"Last time: {', '.join(x for x in (what, by.get(s.key)) if x)}" if what else None})
    recorded = {n for n in labs.recorded}
    known = [common.lab_display(n) or n for n in common.lab_defs() if n not in recorded]
    return {"today": labs.today.isoformat(), "yours": yours, "labs": sorted((n for n in known if _fold(n) not in had), key=str.casefold), "units": list(UNITS)}


# ---------------------------------------------------------------- in words

def _day_said(at, today, *more):
    """"Fri 3 Apr 2026 at 08:30, 38 weeks ago", and more. at: the time as it's kept."""
    kept = routes_manual._display(at)
    day = datetime.date.fromisoformat(kept[:10])
    said = f"{DAYS[day.weekday()]} {phone_review._date(kept[:10])}" + (f" at {kept[11:]}" if len(kept) > 10 else "")
    return ", ".join([said, phone_labs._age(kept[:10], today)[0].removeprefix("last taken "), *(x for x in more if x)])


def _range_said(p):
    """A number's range and flag. p: series._judged's."""
    words = series._range_said(p)
    if words is None:
        return f"flagged {phone_labs.FLAG_SAID[_flag(p)].lower()}, {phone_labs.NO_RANGE}" if _flag(p) in ("low", "high") else \
            f"flagged, {phone_labs.NO_RANGE}" if _flag(p) else phone_labs.NO_RANGE
    both, flag = p["lo"] is not None and p["hi"] is not None, _flag(p)
    if flag == "low" and p["lo"] is not None and p["v"] <= p["lo"]:
        return f"below {words}" if both else f"below its range, {words}"
    if flag == "high" and p["hi"] is not None and p["v"] >= p["hi"]:
        return f"above {words}" if both else f"above its range, {words}"
    if flag:
        return f"flagged{'' if flag == 'flagged' else ' ' + flag}, range {words}"
    return f"within {words}" if both else f"within its range, {words}"


def _flag(p):
    f = str(p["flag"] or "").strip()
    return series.FLAGS.get(f[:1].upper(), "flagged") if f else None


def _result(name, r, s, labs):
    """(a result's name and value with its unit, its range and flag), as it'll be kept. s: the lab it's on, r: read_row's."""
    if r["x"] is None:
        return f"{name} {phone_review.quoted(r['reported'])}", IN_WORDS + (f", range {r['range']}" if r["range"] else "")
    p = series._judged(s, [r["t"], r["x"], r["lo"], r["hi"], r["flag"], r["reported"], "", r["edge"]], labs.rcfg)
    series._apart(p)
    return f"{name} {' '.join(x for x in (p['text'], units.said(r['unit'])) if x)}", _range_said(p)


def _beside(recorded, r, labs, known):
    """The sentences after a result: that its unit is missing, or that it's far from the last one, or that no lab is called so."""
    there = labs.recorded.get(recorded) or []
    if not there:
        return [] if known else [NEW_LAB]
    for s in there if r["x"] is not None else ():
        last, lab, p = labs.last(s)
        v, unit = (series._num(p[1]), str(lab.get("unit") or "")) if last else (None, "")
        f = _factor(recorded, r["unit"], unit) if last else None
        if v is None or f is None:
            continue
        said = units.said(phone_review.line(unit, 40))
        words = [f"No unit: last time it was in {said}."] if said and not r["unit"] else []
        x = float(r["x"]) * float(f)
        if v and x and not 1 / FAR < x / v < FAR:
            q = series._judged(lab, p, {})
            series._apart(q)
            words.append(f"Last time it was {' '.join(y for y in (q['text'] or series._short(v), said) if y)}.")
        return words
    return []


# ---------------------------------------------------------------- what's asked

def _hash(*of):
    return hashlib.sha256(json.dumps(of).encode()).hexdigest()[:16]


def _picked(q, answers):
    """q (phone_review._ask's) with the answer sent for it."""
    a, q["shown"] = q["ask"], True
    if (v := answers.get(a["id"])) is not None:
        if not phone_review._fits(q, v):
            raise Refused(400, phone_review.NOT_ASKED)
        a["picked"] = v
    return q


def _lab_ask(name, some, labs):
    """Which of the labs Labs shows under one name is meant."""
    def said(s):
        last = max((*s.points[-1:], *s.texts[-1:]), key=lambda p: p.t)
        return f"{s.recorded}: {phone_labs._cut(last.said, 40)}{' ' + s.unit if s.unit and not phone_labs._in_words(last) else ''}, {phone_review._date(last.day)}"
    return phone_review._ask("lab:" + _hash(_fold(name)), f"You have more than one lab called {phone_review.quoted(name)}. Which one is it?",
                             [(s.key, said(s)) for s in some], True, kind="lab")


def _unit_asks(c):
    """The unit questions of what routes_manual.checked read, in the review's words: here nothing came in a file."""
    out = phone_review._unit_asks(c.unit_plan["asked"])
    for q in out:
        q["ask"]["id"] = "unit:" + c.unit_keys[q["ref"]]
        q["ask"]["said"] = q["ask"]["said"].replace(". This file has it in ", ". You've typed it in ")
    return out


def _already_ask(those, one):
    return phone_review._ask("already:" + _hash(sorted(those)), f"Save {'it' if one else 'them'} again?",
                             [("leave", f"No, leave {'it' if one else 'them'} out"), ("again", f"Yes, save {'it' if one else 'them'} again")], False, "leave", kind="already")


def _already_said(those, again):
    one, then = len(those) == 1, "will be saved again" if again else "won't be saved again"
    if one:
        return f"{those[0]} is here already, {'and' if again else 'so'} it {then}."
    more = f" and {len(those) - 3} more" if len(those) > 3 else ""
    names = ", ".join(those[:3]) + more if more else phone_review._and(those)
    return f"{len(those)} of these are here already, {'and' if again else 'so they'} {then}: {names}."


# ---------------------------------------------------------------- results

def _here(c, labs):
    """The numbers of the rows whose result is here already: found as an import's are, or the same value of the same test that
    day from anywhere (crossmatch.match), which the web page leaves for Labs to ask about."""
    of, out = {n: c.lab["labs"][i] for i, ns in c.row_series.items() for n in ns}, set()
    for n, r, *_ in c.got:
        s, p = of[n], [r["t"], r["x"], r["lo"], r["hi"], r["flag"], r["reported"], "", r["edge"]]

        def same(x):
            if not isinstance(x, dict) or not isinstance(x.get("name"), str):
                return False
            mine = {"name": s["name"], "unit": r["unit"], "key": s.get("key"), "imp": None}
            if x["name"] == s["name"]:   # (one named for its unit is still its test: units.test_of)
                mine.update(name=units.test_of(x), key=x.get("key"), loinc=x.get("loinc"))
            return not x.get("watch") and crossmatch.same_test(mine, x) and any(crossmatch.match(mine, p, x, q) for q in x.get("pts") or [])
        if c.dup_rows.get(n) or n in c.copy_rows or r["x"] is not None and any(map(same, labs.raw)):
            out.add(n)
    return out


class _Typed:
    """What a form's fields became. problems, asks (phone_review._ask's), said, already, button: the answer's. body, c: what
    routes_manual.save takes, None with nothing to save."""

    def __init__(self, db, pid, uid, sent, answers):
        self.db, self.pid, self.answers = db, pid, answers
        self.now, self.files = settings.local_now(db, uid), routes_manual._Files(db, pid)   # (none is ever named here)
        self.problems, self.asks, self.said, self.already, self.button, self.body, self.c = [], [], [], None, None, None, None
        self.read(sent, uid)

    def bad(self, row, found):
        self.problems += [{"row": row, "field": f, "said": w} for f, w in found]
        return bool(found)

    def left_out(self, those, what):
        """Whether what's here already is left out. those: each in words; what: what tells it from another."""
        q = _picked(_already_ask(what, len(those) == 1), self.answers)
        again = q["ask"]["picked"] == "again"
        self.already, self.body.keep_duplicates = _already_said(those, again), again
        return q, not again

    def picks(self):
        """The unit questions' answers, as routes_manual.save takes them."""
        return {q["ref"]: routes_manual.UnitPick.model_construct(**{"target": None, **q["send"][q["ask"]["picked"]], "key": self.c.unit_keys[q["ref"]]})
                for q in self.asks if q["kind"] == "unit"}


class _Results(_Typed):
    """Results typed in from one paper: one day, one laboratory."""

    def read(self, sent, uid):
        self.labs, self.known, rows = _Labs(self.db, self.pid, uid), _known(), sent.get("rows")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise Refused(400, UNREAD)
        if len(rows) > ROWS:
            raise Refused(400, TOO_MANY)
        head = _fields(sent, ("day", "time", "lab"))
        at, found = _when(head["day"], head["time"], self.now)
        stop = self.bad(None, found + list(_too_long({"lab": head["lab"]}).items()))
        typed_ = [(n, _fields(r, ROW)) for n, r in enumerate(rows)]
        typed_ = [(n, r) for n, r in typed_ if any(r[f] for f in ROW if f != "unit")]   # (a unit alone is the form's)
        good = self._good(typed_, at or (self.now.date().isoformat(), ""), head["lab"])
        if good and not stop:   # (with no day, what's here already can't be told)
            self._look(good)

    def _good(self, typed_, at, lab):
        """[(place, routes_manual's row)] of the rows with nothing wrong."""
        out, had = [], {}
        for n, r in typed_:
            row = routes_manual.Row.model_construct(date=at[0], time=at[1], lab=lab, **r)
            (_, got, _, _), = routes_manual.read([row])
            found = _row_problems(r, got)
            if not found and got is None:
                found = [("value", UNREAD)]
            if not found and len(r["test"]) > NEW_NAME and not self.labs.find(r["test"]):
                found = [("test", f"This name is too long: {NEW_NAME} characters at most.")]
            if not found:
                same = (_fold(self._lands(r["test"])), got["cmp"], _fold(got["reported"]) if got["x"] is None else got["x"], common.unit_key(got["unit"]))
                if same in had:
                    found = [("test", f"This is the same as result {had[same] + 1}.")]
                had.setdefault(same, n)
            if not self.bad(n, found):
                out.append((n, row))
        return out

    def _lands(self, name):
        some = self.labs.find(name)
        return some[0].recorded if some else common.canonical_lab(name) or self.known.get(_fold(name)) or name

    def _own(self, rows):
        """({row number: the lab it goes in} for those typed by a name Labs has, the rows, that lab's name in place of theirs
        where they'd go elsewhere by it). Asks which where two labs have it."""
        own, out, asked = {}, [], {}
        for k, (_, row) in enumerate(rows, start=1):
            some, name = self.labs.find(row.test), _fold(row.test)
            if len({s.recorded for s in some}) > 1:
                if name not in asked:
                    asked[name] = _picked(_lab_ask(row.test, some, self.labs), self.answers)
                    self.asks.append(asked[name])
                some = [s for s in some if s.key == asked[name]["ask"]["picked"]] or some
            if some:
                own[k] = some[0].recorded
            to = own.get(k) or self._lands(row.test)
            out.append(row if (common.canonical_lab(row.test) or row.test) == to else row.model_copy(update={"test": to}))
        return own, out

    def _check(self, rows):
        """routes_manual.checked's of the rows, as body and c. Whether nothing's wrong with them."""
        self.asks = []
        own, named = self._own(rows)
        self.body = routes_manual.Rows.model_construct(rows=named, items=[], units={}, save=True, keep_duplicates=False)
        self.c = routes_manual.checked(self.db, self.pid, self.body, self.files, own)
        # (what's let through here and isn't there: said, never passed over)
        return not any([self.bad(rows[k - 1][0], [("value", f"This result {'; '.join(why)}.")] if why else []) for k, _, why, _ in self.c.got])

    def _look(self, rows):
        if not self._check(rows):
            return
        q, here = None, sorted(_here(self.c, self.labs))
        if here:
            of = f" on {phone_review._date(rows[0][1].date)}" if len(here) == 1 else ""
            q, out = self.left_out([self._words(k)[0] + of for k in here], [[getattr(rows[k - 1][1], f) for f in ("date", "time", "test", "value", "unit")] for k in here])
            if out:
                rows = [r for k, r in enumerate(rows, start=1) if k not in here]
                if not rows or not self._check(rows):
                    self.asks, self.c = [q], None
                    return
        if not phone_review._open(self.asks):   # (which lab it is comes first: its unit is what's asked next)
            self.asks += [_picked(x, self.answers) for x in _unit_asks(self.c)]
        names = phone_review._names_as_saved([x for x in self.asks if x["kind"] == "unit"], self.c.unit_plan["asked"])
        self.asks += [q] if q else []
        first = self.c.got[0][1]
        self.said = [_day_said(first["t"], self.labs.today, first["lab"] and f"from {first['lab']}")]
        for k, *_ in self.c.got:
            head, tail, more = self._words(k, names)
            self.said.append(f"{head}, {tail}" + (". " + " ".join(more) if more else ""))
        self.button = f"Save {phone_review._n(len(rows), 'result', 'results')}"

    def _words(self, k, names=None):
        """(row k's name and value, its range and flag, [what's said after it]). names: phone_review._names_as_saved's."""
        r, i = self.c.got[k - 1][1], next(i for i, ns in self.c.row_series.items() if k in ns)
        every = self.c.lab["labs"]
        to = (names or {}).get(i, every[i]["name"])
        name = phone_review.line(self.labs.name(to, [x["name"] for x in every]), phone_labs.NAME)
        return *_result(name, r, {"name": to, "unit": every[i]["unit"]}, self.labs), _beside(to, r, self.labs, bool(common.canonical_lab(r["test"]) or self.labs.find(r["test"])))


# ---------------------------------------------------------------- a visit

class _Visit(_Typed):
    def read(self, sent, uid):
        v = _fields(sent, ("day", "time", *VISIT))
        at, found = _when(v["day"], v["time"], self.now)
        self.bad(None, found + list(_too_long({f: v[f] for f in VISIT}).items()))
        if not any(v[f] for f in VISIT):
            if sent.get("save") is True:
                self.bad(None, [("title", NO_VISIT)])
            return
        if self.problems:
            return
        item = {"kind": "visit", "date": at[0], "time": at[1], **{f: v[f] for f in VISIT}}
        self.body = routes_manual.Rows.model_construct(rows=[], items=[item], units={}, save=True, keep_duplicates=False)
        c = routes_manual.checked(self.db, self.pid, self.body, self.files)
        rec, = c.recs
        if self.bad(None, [("day" if f == "date" else f, f"This visit {why}.") for f, why in rec["fields"].items()]):
            return
        made = rec["parts"]["events"][0]
        e, d = made["event"], made["detail"]
        if c.found.get(rec["n"]):
            q, out = self.left_out([f"{e['title']} on {phone_review._date(e['t'][:10])}"], [[*at, e["title"], d["where"], d["who"]]])
            self.asks = [q]
            if out:
                return
        self.c = c
        self.said = [_day_said(e["t"], self.now.date()), e["title"], *(f"{label}: {phone_review.line(d[f], phone_review.NOTE)}" for f, label in
                     (("who", "With"), ("where", "At"), ("dx", "Diagnosis"), ("note", "Note")) if d[f])]
        self.button = "Save this visit"


# ---------------------------------------------------------------- the answer

KINDS = {"labs": _Results, "visit": _Visit}


def _answer(t):
    out = {"problems": t.problems, "said": t.said, "asks": [q["ask"] for q in t.asks], "already": t.already, "button": t.button,
           "can_save": bool(t.button) and not t.problems and not phone_review._open(t.asks)}
    return {**out, "seen": _hash(out), "import": None}


def typed(db, pid, who, sent, ip=None):
    """The answer for what's in the form (sent: the body), saved with "save": true: (it, whether it was saved). Raises
    Refused with the answer in it: 400 for a problem or nothing to save, 409 while something has to be answered first, for what's
    all here already, and where it isn't what the form was told ("seen", when it's sent), as records came in between."""
    kind = sent.get("kind") if isinstance(sent, dict) else None
    answers = sent.get("answers") or {} if isinstance(sent, dict) else None
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(answers, dict):
        raise Refused(400, UNREAD)
    t = KINDS[kind](db, pid, who["id"], sent, answers)
    out = _answer(t)
    if sent.get("save") is not True:
        return out, False
    if t.problems:
        raise Refused(400, MARKED, out)
    if phone_review._open(t.asks):
        raise Refused(409, phone_review.OPEN, out)
    if sent.get("seen") is not None and sent["seen"] != out["seen"]:
        raise Refused(409, CHANGED, out)
    if not t.button:
        raise Refused(409, phone_review.ALL_HERE, out) if t.already else Refused(400, NOTHING, out)
    t.body.units = t.picks()
    try:
        got = routes_manual.save(db, pid, t.body, who, t.c, t.files, ip=ip)
    except HTTPException as e:
        if e.status_code != 409:
            raise
        got = None
    if got is None or isinstance(got, JSONResponse):   # (changed since it was looked at, a moment ago)
        raise Refused(409, CHANGED, _answer(KINDS[kind](db, pid, who["id"], sent, answers)))
    return {**out, "button": None, "can_save": False, "import": got["import_id"]}, True
