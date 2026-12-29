"""The kinds of value the records' fields hold: one table, asked both of a file being added and of what is stored.

  wrong(data)               what importers.check says of a parse()'s data: a sentence for each field of the table that holds
                            another kind of value than it says. A field left out, or none, is fine; one not in the table is
                            left alone
  shown(event, detail)      what the page needs of an event besides
  read(part, value, left)   a stored value as it's read (records.py, watch_store.py): what the table's part allows as it is,
                            the rest left out, or kept as text or a number where that loses nothing, and what its readers
                            can't do without there, if empty. left: a list each value left out is added to (its field's name),
                            for an export to say how many. The app's own names (NOTES) are taken out first
  unnoted(part, value)      a stored value without those names only, for what goes by a row as it was saved

A part is one of PARTS: "event", "detail", "series", "point", "text point", "cost", "watch" or "meta", an import's
profile-wide lists. A field a page or the server starts to read goes in here, with its kind, and both ends follow."""
import datetime, decimal, itertools, json, math, re

from . import config
from .importers import MAX_NAME

GONE = object()   # read(): the value can't be read as its kind
NUMBERS = frozenset((int, float, decimal.Decimal))
SAID = 40   # wrong(): sentences at most


def as_text(v):
    """A value stored where text goes, as text: a list of texts' words joined, anything else as JSON writes it."""
    if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
        return " ".join(v)[:MAX_NAME]
    return json.dumps(v, ensure_ascii=False, default=str)[:MAX_NAME]


class Kind:
    """A value on its own: word, how a refusal says it; types, the ones it may be; read, what another becomes."""
    def __init__(self, word, types, read=None):
        self.word, self.types, self.other = word, frozenset(types), read or (lambda v: GONE)

    def holds(self, v):
        return type(v) in self.types or not isinstance(v, bool) and isinstance(v, tuple(self.types))   # (an importer's own number)

    def wrong(self, v, at):
        if not self.holds(v):
            yield at, self.word

    def read(self, v, left, at):
        if self.holds(v):
            return v
        v = self.other(v)
        if v is GONE:
            left.append(at)
        return v


class Said(Kind):
    """Text a file may give as a number too (a result's value): shown as text."""
    def wrong(self, v, at):
        return () if type(v) in NUMBERS else super().wrong(v, at)


class Count(Kind):
    """A number a file may give as true too: 1."""
    def wrong(self, v, at):
        return () if isinstance(v, bool) else super().wrong(v, at)

    def read(self, v, left, at):
        return int(v) if isinstance(v, bool) else super().read(v, left, at)


class Key(Kind):
    """A source's own name for a record: an empty one is none."""
    def read(self, v, left, at):
        return GONE if isinstance(v, str) and not v.strip() else super().read(v, left, at)


class OwnKey(Key):
    """A key importers.check asks of itself, with what else it asks of one (key_ok)."""
    def wrong(self, v, at):
        return ()


_TIME = re.compile(r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?")


class Day(Kind):
    """A date as text, a time of day after it or not: what a page needs to place it. part: a year, or a year and month, will
    do. What only begins with a date is read as the date. asked: the kind a file is asked for instead, where a date that can't
    be read is no reason to refuse it."""
    def __init__(self, word, part=False, asked=None):
        super().__init__(word, (str,), self.date)
        self.part, self.asked = part, asked

    def wrong(self, v, at):
        return self.asked.wrong(v, at) if self.asked else super().wrong(v, at)

    def holds(self, v):
        if not isinstance(v, str):
            return False
        try:
            if self.part and len(v) in (4, 7):
                return bool(re.fullmatch(r"\d{4}(-\d\d)?", v)) and bool(datetime.date.fromisoformat((v + "-01-01")[:10]))
            return bool(_TIME.fullmatch(v)) and bool(datetime.datetime.fromisoformat(v))
        except ValueError:
            return False

    def date(self, v):
        return v[:10] if isinstance(v, str) and self.holds(v[:10]) and len(v) > 10 else GONE


class Any:
    """Whatever it holds."""
    types = ()

    def wrong(self, v, at):
        return ()

    def read(self, v, left, at):
        return v


class Phones:
    """A field only the phone app reads: held to its kind there, and on a server left as any field nobody reads."""
    def __init__(self, of):
        self.of, self.word, self.types = of, of.word, of.types

    def wrong(self, v, at):
        return self.of.wrong(v, at) if config.PHONE else ()

    def read(self, v, left, at):
        return self.of.read(v, left, at) if config.PHONE else v


class Items:
    """A list of one kind of thing. alone: what a value that isn't a list becomes (one text, a list of it)."""
    word = "a list"

    def __init__(self, of, alone=None):
        self.of, self.alone = of, alone

    def wrong(self, v, at):
        if not isinstance(v, (list, tuple)):
            yield at, self.word
            return
        of = self.of
        fine = of.types if type(of) is Kind else ()
        for i, x in enumerate(v):
            if x is not None and type(x) not in fine:
                yield from of.wrong(x, (*at, i))

    def read(self, v, left, at):
        if not isinstance(v, (list, tuple)):
            if self.alone is None or (v := self.alone(v)) is GONE:
                left.append(at)
                return GONE
        of = self.of
        if type(of) is Kind and all(type(x) in of.types for x in v):
            return v
        got = [None if x is None else of.read(x, left, at) for x in v]
        if all(a is b for a, b in zip(got, v)) and None not in v:
            return v
        return [x for x in got if x is not None and x is not GONE]


class Once(Items):
    """A list that says each thing once: one said again is read once."""
    def read(self, v, left, at):
        v = super().read(v, left, at)
        return v if v is GONE or len(v) == len(once := list(dict.fromkeys(v))) else once


class Row:
    """A list whose places each hold a thing of their own: cells, (name, kind) by place. least: places its readers count on,
    given empty where it has fewer; must: the first places, where it's nothing without them; none: whether a place with
    nothing in it may say so (None), or is given empty too."""
    word = "a list"

    def __init__(self, *cells, least=0, must=(), none=True):
        self.cells, self.least, self.must, self.none = cells, least, must, none

    def wrong(self, v, at):
        if not isinstance(v, (list, tuple)):
            yield at, self.word
            return
        for i, (name, kind) in enumerate(self.cells[:max(len(v), len(self.must))]):
            x = v[i] if i < len(v) else None
            if x is not None:
                yield from kind.wrong(x, (*at, name))
            elif i in self.must:
                yield (*at, name), kind.word

    def read(self, v, left, at):
        if not isinstance(v, (list, tuple)):
            left.append(at)
            return GONE
        out, n = None, len(left)
        if len(v) <= max(self.must, default=-1):
            left.append(at)
            return GONE
        for i, (x, (name, kind)) in enumerate(zip(v, self.cells)):
            got = None if x is None else kind.read(x, left, (*at, name))
            if got is GONE or got is None:
                if i in self.must:
                    del left[n:]   # (the row is one thing left out, not each of its places)
                    left.append(at)
                    return GONE
                got = None if self.none or i >= self.least else ""
            if got is not x:
                out = out or list(v)
                out[i] = got
        out = out or v
        return [*out, *[""] * (self.least - len(out))] if len(out) < self.least else out


class Fields:
    """An object: fields, {name: kind}; empty, {name: what makes one}, what its readers can't do without; by, another
    field's own fields for one value of it: {value: {name: kind}}."""
    word = "an object"

    def __init__(self, fields, empty=None, by=None, given=None):
        self.fields, self.empty, self.given = fields, empty or {}, given
        self.by = {v: {**fields, **more} for v, more in (by or {}).items()}

    def of(self, v):
        kind = v.get("type") if self.by else None
        return self.by.get(kind, self.fields) if isinstance(kind, str) else self.fields

    def wrong(self, v, at):
        if not isinstance(v, dict):
            yield at, self.word
            return
        fields = self.of(v)
        for k, x in v.items():
            if x is not None and (kind := fields.get(k)) is not None:
                yield from kind.wrong(x, (*at, k))

    def read(self, v, left, at):
        if not isinstance(v, dict):
            left.append(at)
            return GONE
        fields, out = self.of(v), v
        for k, x in v.items():
            if (kind := fields.get(k)) is None or x is None and not isinstance(kind, OwnKey):
                continue
            got = GONE if x is None else kind.read(x, left, (*at, k))   # (a key of none is no key)
            if got is not x:
                out = dict(v) if out is v else out
                if got is GONE:
                    del out[k]
                else:
                    out[k] = got
        need = self.empty if self.given is None else self.given(out)
        for k, make in need.items():
            if out.get(k) is None:
                out = dict(v) if out is v else out
                out[k] = make()
        return out


class Named:
    """An object whose names are anyone's and whose values are all of one kind."""
    word = "an object"

    def __init__(self, of):
        self.of = of

    def wrong(self, v, at):
        if not isinstance(v, dict):
            yield at, self.word
            return
        for k, x in v.items():
            if x is not None:
                yield from self.of.wrong(x, (*at, "entry"))   # (its name is anyone's words)

    def read(self, v, left, at):
        if not isinstance(v, dict):
            left.append(at)
            return GONE
        got = {k: None if x is None else self.of.read(x, left, (*at, k)) for k, x in v.items()}
        return v if all(got[k] is v[k] for k in v) else {k: x for k, x in got.items() if x is not GONE}


# ---------------------------------------------------------------- the kinds

def _number(v):
    """A number written as text, as one."""
    try:
        n = float(v) if isinstance(v, str) else math.nan
    except ValueError:
        return GONE
    return n if math.isfinite(n) else GONE


_said = lambda v: as_text(v) if type(v) in NUMBERS else GONE   # noqa: E731
CODE = Kind("text", (str,))                        # a word the app goes by: a key, a type, an address
KEY, OWN_KEY = Key("text", (str,)), OwnKey("text", (str,))
TEXT = Kind("text", (str,), _said)                 # words shown: a number there is kept, as text
VALUE = Said("text", (str,), _said)
NAME = Kind("text", (str,), as_text)               # words a record can't be shown without: anything there is kept, as text
WHEN = Kind("text", (str,), lambda v: as_text(v) if isinstance(v, list) and v and all(isinstance(x, str) for x in v) else GONE)
#                                                    an event's time: as it's written, and none where it isn't text
NUMBER = Kind("a number", NUMBERS, _number)
COUNT = Count("a number", NUMBERS, _number)
MEASURE = Kind("a number or a list", (*NUMBERS, list))   # a day of a phone or watch: a glucose day is counts by level
FLAG = Kind("true or false", (bool, int))
SHOWN = Kind("text or a number", (str, *NUMBERS))  # shown as it is, or an id
YES = Kind("text or true or false", (str, bool, int))
DAY = Day("a date, as 2026-03-02")
TIME = Day("a date and time, as 2026-03-02T09:00:00", part=True)
END = Day("a date and time", part=True, asked=TEXT)
LIST, OBJECT = Items(Any()), Fields({})

_one = lambda v: [v] if isinstance(v, str) and v.strip() else GONE                       # noqa: E731
_condition = lambda v: [{"name": v}] if isinstance(v, str) and v.strip() else GONE       # noqa: E731
TEXTS = Items(TEXT)
SAID_TEXTS = Items(TEXT, alone=_one)   # (a text alone, as a file saved before may have it, is one)
VER = Fields(dict.fromkeys(("server", "source", "at", "of"), CODE))   # whose record it is, and as of when

# what merges work out (edits.FOLDED, edits.ROWS_FROM) and a file may name: each [import, time, ...]
_CAME = Row(("import", SHOWN), ("time", CODE), least=2)

EVENT = Fields({"id": SHOWN, "imp": SHOWN, "t": WHEN, "end": END, "k": CODE, "title": NAME, "sub": TEXT, "sub_t": TEXT, "abn": COUNT,
                "hidden": FLAG, "src": TEXT, "key": OWN_KEY, "ver": VER, "folded": Items(_CAME)},
               {"t": str, "k": str, "title": str})

_AMOUNTS = {"billed": NUMBER, "paid": NUMBER, "owe": NUMBER}
_LINE = Fields({"date": TEXT, "desc": TEXT, "code": TEXT, "billed": NUMBER, "denied": SAID_TEXTS})
_RESULT_ROW = Row(("name", TEXT), ("value", VALUE), ("unit", NAME), ("range", TEXT), ("flag", TEXT), least=5)
_REPORT = Row(("part", TEXT), ("text", TEXT), ("kind", FLAG), least=2, none=False)
_DETAIL_EMPTY = {"labday": {"ids": list}, "conversation": {"messages": list}, "letter": {"html": str}}
DETAIL = Fields({
    "type": CODE, "src": TEXT, "note": TEXT, "status": TEXT, "provider": TEXT, "name": TEXT, "where": TEXT, "who": TEXT, "end": TEXT,
    "url": CODE, "ext": CODE, "docType": CODE,                                                                       # a document
    "ids": Once(SHOWN), "rows": Items(_RESULT_ROW), "rowsFrom": Items(_CAME), "keys": Items(KEY), "report": Items(_REPORT),   # lab results
    "order": TEXT, "collected": TEXT, "resulted": TEXT, "specimen": TEXT, "lab": TEXT, "comments": SAID_TEXTS, "dx": TEXT,
    "scan": Fields({"doc": CODE}), "fixed": Named(Fields({"by": TEXT, "was": LIST})),
    "procs": SAID_TEXTS,                                                                                             # a visit
    "admit": TEXT, "discharge": YES, "how": TEXT, "admission": TEXT, "transfer_from": TEXT, "transfer_to": TEXT, "lastResult": TEXT,
    "results": SHOWN,                                                                                                # a stay
    "instructions": TEXT, "prescriber": TEXT, "rxnorm": TEXT, "pharmacy": TEXT, "daysSupply": SHOWN, "quantity": SHOWN,   # a medication
    "vaccine": TEXT, "code": TEXT, "system": TEXT, "dose": TEXT, "amount": TEXT, "route": TEXT, "site": TEXT, "lot": TEXT,
    "manufacturer": TEXT, "performer": TEXT, "reason": TEXT,                                                         # a vaccine
    "subject": TEXT, "messages": Items(Fields({"t": TEXT, "from": TEXT, "body": TEXT, "att": SAID_TEXTS}, {"from": str, "body": str})),
    "html": TEXT, "text": TEXT, "parts": Items(Fields({"body": TEXT, "sub": TEXT})),                                 # a letter
    "insurer": TEXT, "kind": TEXT, "claimId": TEXT, **_AMOUNTS, "deductible": NUMBER, "original": Fields(_AMOUNTS), "plan": TEXT,
    "network": TEXT, "drug": TEXT, "ndc": TEXT, "rxNumber": TEXT, "replacedBy": TEXT, "denied": SAID_TEXTS, "lines": Items(_LINE),
    "visit": Fields({"date": TEXT, "end": TEXT, "provider": TEXT, "facility": FLAG}),
    "coverage": Fields(dict.fromkeys(("member", "payor", "plan", "relationship"), TEXT))},                           # a claim
    by={"result": {"dx": SAID_TEXTS}, "visit": {"billed": SHOWN}},
    given=lambda d: _DETAIL_EMPTY.get(d.get("type"), {}) if isinstance(d.get("type"), str) else {})

POINT = Row(("time", TIME), ("number", NUMBER), ("low", NUMBER), ("high", NUMBER), ("flag", TEXT), ("value", TEXT), ("source", TEXT),
            ("edge", TEXT), least=2, must=(0, 1))
TEXT_POINT = Row(("time", TIME), ("text", TEXT), ("source", TEXT), least=2, must=(0, 1))
SERIES = Fields({"name": NAME, "unit": NAME, "reported": NAME, "panel": TEXT, "n": NUMBER, "loinc": CODE, "key": OWN_KEY, "imp": SHOWN,
                 "src_fmt": CODE, "records": Items(CODE), "watch": FLAG, "pts": Items(POINT), "txt": Items(TEXT_POINT),
                 **dict.fromkeys(("same", "apart", "unlisted", "onDraw"), OBJECT)})   # (worked out as the records are put together)

COST = Fields({"id": SHOWN, "d": TEXT, "ins": TEXT, **_AMOUNTS, "ded": NUMBER, "status": TEXT, "kind": TEXT, "cat": TEXT, "prov": TEXT,
               "title": TEXT}, {"d": str})

_PROBLEM = Fields({"name": TEXT, "type": TEXT, "status": TEXT, "date": TEXT, "code": TEXT, "system": TEXT, "substance": TEXT, "dated": Phones(TEXT),
                   "criticality": TEXT, "severity": TEXT, "reactions": SAID_TEXTS, "src": TEXT, "key": OWN_KEY, "ver": VER})
_UPCOMING = Fields({"t": TEXT, "title": TEXT, "who": TEXT, "where": TEXT, "dx": TEXT, "procs": SAID_TEXTS, "src": TEXT, "key": OWN_KEY, "ver": VER},
                   {"title": str})
_CONDITION = Fields({"name": TEXT, "code": TEXT, "system": TEXT, "onset": TEXT, "death": FLAG, "note": TEXT})
_RELATIVE = Fields({"relation": TEXT, "code": TEXT, "name": TEXT, "conditions": Items(_CONDITION, alone=_condition), "deceased": FLAG,
                    "deathAge": TEXT, "note": TEXT, "src": TEXT, "key": KEY, "ver": VER})
_PAYMENT = Fields({"d": TEXT, "payee": TEXT, "amount": NUMBER, "group": TEXT, "account": TEXT, "memo": TEXT, "hsa": TEXT, "est": FLAG,
                   "before": TEXT, "key": KEY, "receipt": CODE, "claim": CODE, "via": TEXT})
_LISTS = {
    "problems": Items(_PROBLEM), "upcoming": Items(_UPCOMING), "familyHistory": Items(_RELATIVE),
    "milestones": Items(Fields({"date": TEXT, "label": TEXT, "primary": FLAG})),
    "clinicWeights": Items(Row(("time", DAY), ("weight", NUMBER), ("source", TEXT), least=2, must=(0, 1))),
    "outOfPocket": Fields({"payments": Items(_PAYMENT)}), "source": TEXT, "built": TEXT}
META = Fields(_LISTS)

_READING = lambda *more: Items(Row(("time", DAY), *more, ("source", TEXT), ("app", TEXT), must=(0,)))   # noqa: E731
_MEASURED = ("value", NUMBER)
WATCH = Fields({
    "tz": TEXT, "updated": TEXT, "last_payload": TEXT, "source": TEXT,
    "metrics": Items(Fields({"key": CODE, "name": TEXT, "unit": TEXT, "group": TEXT, "typed": Items(CODE),
                             "pts": Items(Row(("day", DAY), ("value", MEASURE), least=2, must=(0,)))},
                            {"key": str, "name": str, "group": str, "pts": list})),
    "exercise": Items(Fields({"start": TEXT, "end": TEXT, "kind": TEXT, "name": TEXT, "minutes": NUMBER, "key": KEY},
                             {"name": str})),
    "ecg": Items(Fields({**dict.fromkeys(("type", "start", "end", "classification", "device", "lead", "software", "symptoms", "unit", "via"), TEXT),
                         "key": KEY, "rate": NUMBER, "samples": NUMBER, "avg_hr": NUMBER, "wave": FLAG})),
    "bp_readings": _READING(("systolic", NUMBER), ("diastolic", NUMBER), ("pulse", NUMBER)),
    **dict.fromkeys(("temp_readings", "spo2_readings", "glucose_readings"), _READING(_MEASURED)),
    "med_doses": Items(Row(("time", CODE), ("name", TEXT), ("status", CODE), ("dose", NUMBER), ("unit", TEXT), ("app", TEXT), least=3, must=(0, 2))),
    "heights": Items(Row(("day", DAY), ("height", NUMBER), ("source", TEXT), ("unit", TEXT), least=2, must=(0, 1)))})

# the kinds of event a record may be (docs/importers.md; "contact", encounters.py's): the page's others are its own, made of
# the watch's data, the journal and cycle tracking
RECORDS = frozenset(("lab", "labitem", "imaging", "study", "procedure", "immunization", "visit", "stay", "med", "document", "letter",
                     "message", "appt_msg", "auto_msg", "claim", "rx", "contact"))

# parts of an export that go to tables of their own, which check the rest of them (export.restore)
KEPT = {"journal": Items(OBJECT), "insurance": Items(Fields({"kind": TEXT, "relation": TEXT})), "requests": Items(Fields({"rule": TEXT}))}

# Names the app keeps for its own notes while it puts the records together. A stored row that has one says nothing by it:
#   any that starts with "_", in an event or a profile-wide part: the keys a record is found by (edits.IDENT), each document's
#     links, key and what Sanguity made of it (doccat.LINKS, KEYS, MADE), what's hidden and which records hold a file
#     (edits.UNLISTED, HIDDEN, FILES)
#   an event's "keyDoc", a document's mark as a key one (doccat.annotate), and "folded", what merges put in it (edits.FOLDED)
#   details' "same", what same-result decisions add (crossmatch.apply)
NOTES = {"event": ("_", ("keyDoc", "folded")), "meta": ("_", ()), "detail": (None, ("same",))}

PARTS = {"event": EVENT, "detail": DETAIL, "series": SERIES, "point": POINT, "text point": TEXT_POINT, "cost": COST, "watch": WATCH, "meta": META}


# ---------------------------------------------------------------- asked of a file, and of what's stored

def _said_of(what, at, word):
    """The sentence for a value of another kind at `at` in what."""
    if what == "the watch data" and at:
        if len(at) < 3 or not isinstance(at[1], int):
            return f"the watch data's {' '.join(map(str, at))} must be {word}"
        what, at = f"the watch data's {'metric' if at[0] == 'metrics' else at[0]} {at[1]}", at[2:]
    return f"{what}: {_place(at)} must be {word}" if at else f"{what} must be {word}"


def _place(at):
    """Where in a record a value is, in words: "its rows 2's unit" is said "the unit in its rows 2"."""
    names, said = list(at), []
    while names:
        n = names.pop(0)
        said.append(f"{n} {names.pop(0)}" if names and isinstance(names[0], int) else str(n))
    if isinstance(at[-1], int) or len(said) == 1:
        return ("entry " + str(at[-1]) + " in its " + "'s ".join([*said[:-1], str(at[-2])])) if isinstance(at[-1], int) else "its " + said[0]
    return f"the {said[-1]} in its " + "'s ".join(said[:-1])


def _all(data):
    """(what holds it, the part it's of, the value) of each of data's records."""
    for i, e in enumerate(data["events"]):
        if isinstance(e, dict):   # (by its id, or by its place where that isn't one)
            yield f"event {e.get('id')!r}" if e.get("id") is None or SHOWN.holds(e["id"]) else f"event {i}", EVENT, e
    for k, d in data["details"].items():
        if isinstance(d, dict):
            yield f"details[{k!r}]", DETAIL, d
    for part, what, items in (("labs", "lab series", SERIES), ("costs", "costs", COST)):
        for i, x in enumerate(data[part]):
            yield f"{what} {i}", items, x
    if data.get("watch") is not None:
        yield "the watch data", WATCH, data["watch"]
    for part, kind in {**_LISTS, **KEPT}.items():
        x = data.get(part)
        if x is None:
            continue
        if part == "outOfPocket" and isinstance(x, dict) and isinstance(x.get("payments"), (list, tuple)):
            part, kind, x = "payment", kind.fields["payments"], x["payments"]
        if isinstance(kind, Items) and isinstance(x, (list, tuple)):
            for i, y in enumerate(x):
                if y is not None:
                    yield f"{part} {i}", kind.of, y
        else:
            yield f"data[{part!r}]", kind, x


def wrong(data):
    """See above. data: its top-level parts are lists and objects already (importers.check)."""
    said = (_said_of(what, at, word) for what, kind, x in _all(data) for at, word in kind.wrong(x, ()))
    return list(itertools.islice(said, SAID))


def unnoted(part, value):
    """A stored value of a part without the app's own names (NOTES)."""
    if part not in NOTES or not isinstance(value, dict):
        return value
    start, names = NOTES[part]
    ours = [k for k in value if k in names or start and k.startswith(start)]
    return {k: x for k, x in value.items() if k not in ours} if ours else value


def read(part, value, left=None):
    """See above. None when the value isn't what the part is at all (an event that isn't an object)."""
    if value is None:
        return None
    left = [] if left is None else left
    value = unnoted(part, value)
    if part == "detail" and isinstance(value, dict):
        value = _rows_kept(value, left)
    got = PARTS[part].read(value, left, (part,))
    return None if got is GONE else got


def shown(event, detail):
    """An event and its details for a page, in place, when the page couldn't list it: one of a kind Sanguity doesn't have as a
    report, a lab day's details with a list of its results."""
    if event["k"] not in RECORDS:
        event["k"] = "study"
    if event["k"] == "lab" and detail is not None and detail.get("ids") is None:
        detail["ids"] = []


def listed(events):
    """The events as the page lists them: a result only under its lab day, as every importer says it (hidden)."""
    return [{**e, "hidden": 1} if e.get("k") == "labitem" and not e.get("hidden") else e for e in events]


def _rows_kept(d, left):
    """A result's details without the rows that aren't lists, nor what's kept beside them, row by row."""
    rows = d.get("rows")
    if not isinstance(rows, list) or all(isinstance(r, list) for r in rows):
        return d
    keep = [i for i, r in enumerate(rows) if isinstance(r, list)]
    left += [("rows",)] * sum(r is not None and not isinstance(r, list) for r in rows)
    return {**d, **{k: [d[k][i] for i in keep] for k in ("rows", "keys", "rowsFrom") if isinstance(d.get(k), list) and len(d[k]) == len(rows)}}
