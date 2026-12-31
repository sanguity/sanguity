#!/usr/bin/env python3
"""What every function that makes a record's key gives for made-up arguments, so a second writer can be held to it.

  keys.py --code ROOT --out DIR [--count 200] [--seed 1]

writes DIR/made.json and DIR/keys/<name>.json, one for each entry of TABLE: a list of [arguments, result] in canon.py's
form, the result canon.Refused when the function raises. The arguments are a fixed list of awkward inputs, each in every place
it fits, and then --count seeded ones. The pepper and the data key are the constants below; no database is opened.

Arguments that JSON can't say are written as what they're made from: a time as its ISO text (the function gets the
datetime), bytes as hex (the function gets the bytes, or a file holding them), a C-CDA entry as its ids'
[root, extension, nullFlavor]."""
import argparse, collections, copy, datetime, hashlib, io, json, os, platform, random, sqlite3, subprocess, sys, tempfile, time
import types, unicodedata
from importlib import metadata
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canon

PEPPER = bytes(range(32))
DATA_KEY = bytes(range(100, 132))
NOW = "2026-11-15T12:00:00+00:00"
COUNT = 40      # seeded inputs per function, after the fixed ones

# ---------------------------------------------------------------- the inputs

SPACES = [chr(c) for c in range(0x110000) if chr(c).isspace()]   # every one str.split knows
MARKS = "\u200b\u200c\u200d\u2060\ufeff\u00ad\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u061c"
TEXTS = [None, "",
         *(f"{c}Ab{c}{c}Cd{c}" for c in SPACES),
         *(f"a{c}b" for c in MARKS),
         "Stra\u00dfe", "\u0130stanbul", "IBUPROFEN\u0130500", "\ufb01brinogen", "\u039f\u0394\u039f\u03a3",
         "Caf\u00e9", "Cafe\u0301", "\u03b2\u2082-microglobulin", "10\u00b3/\u03bcL", "10\u00b3/\u00b5L",
         "\u0663\u0664", "\u096b", "\uff15", "\u00b2\u2082\u00bd",
         "a\ud800b",                  # a lone surrogate
         "\x1c \u00a0",                # nothing but spaces: empty once trimmed
         "n" * 1000]                 # past every cut the functions make (16 to 500 characters)
HUGE = "n" * 10000            # one row each of a few functions that hash, keep or even out a text whole
NUMBERS = [0, -1, 5, 5.0, -0.0, 0.0, 1e16, 1e-7, 2.675, 10 ** 400, float("inf"), float("nan")]
VALUES = [*TEXTS, *NUMBERS, True, False, ["x", "it's"], {"a": 1.5}, ["\x1e\u03a3", 9]]

# Every fixed input goes into one argument of each function; each other argument of text gets these, which hold every
# way the list above tries to catch a wrong port out, several to a string: spaces Rust's trim leaves (U+001C to U+001F)
# and others at both ends and in runs, marks that don't show, letters whose case or form changes, other scripts' digits
PROBES = [None, "",
          "\x1c\u00a0Ab\x1d\x1e  Cd\t\u2028\u3000\x1f",
          "\u200b\ufeffSTRA\u00df \u0130 \ufb01 \u039f\u0394\u039f\u03a3 Caf\u00e9 Cafe\u0301 \u03b2\u2082 10\u00b3/\u03bcL \u00b5 \u0663\uff15\u00bd\u200e",
          "a\ud800b"]

# what the seeded inputs are put together from
NAMES = ["Glucose", "Hemoglobin A1c", "vitamin B12", "Omega-3", "amlodipine 5 mg-benazepril 20 mg", "TAB", " / ", "(", "%",
         " ", "  ", "-", "_", "|", ":", ",", ".", "\u00df", "\u0130", "\ufb01", "\u03a3", "\u00e9", "e\u0301", "'", '"', "\\", "\n", "\t", "\x1c",
         "\x1f", "\x1e", "\u00a0", "\u2028", "\u200b", "\u212b", "\uff21", "\U0001f600", "\U00010400", "\x00", "A", "z", "7"]
UNITS = ["mg/dL", "gm/dL", "10*3/uL", "x10E3/uL", "10\u00b3/\u00b5L", "10^6/uL", "thou/cmm", "mIU/L", "mEq/L", "mL/min/1.73m^2",
         "ratio", "%", "seconds", "mm[Hg]", "/100 WBC", "\u03bc", "\u00b5", " ", "\u00a0", "U", "l", "K"]
DATES = ["2026", "-", "03", "14", "T", "09:30", ":00", "Z", "+05:30", " ", "2024-03-04", "2025-12-31T23:59:59.5", "03/04/2025"]
CODES = ["2345-7", "4548-4", "E11.9", "I10", "91309", "A", "-", ".", "^", "|", " ", "2.16.840.1.113883", "urn:oid:", "0"]
KINDS = ["lab", "labitem", "visit", "med", "document", "problem", "letter", "claim", "rx", " ", "A"]
MONEY = ["12", ".", "5", "0", "-", ",", "$", "e", "1234567", " "]
PAID = ["Visa ", "Check ", "123456789", "1234-5678 9012", "4321", "12345", "2026-03-14", " ", "\u00a0", "\u202e", "\x00", "-",
        "_", ".", "\u00e9", "\u0663\u0664\u0665\u0666\u0667\u0668\u0669\u0660\u0661"]


class P:
    """One argument: what its seeded values are put together from, the fixed inputs it can take, and a plain value
    for when another argument is the one being tried."""

    def __init__(self, pool, base, fixed=TEXTS, make=None):
        self.pool, self.base, self.fixed = pool, base, fixed
        self.make = make or self.text

    def text(self, rng):
        return "".join(rng.choice(self.pool) for _ in range(rng.randint(1, 5)))


def name(base="Glucose"):
    return P(NAMES, base)


def unit(base="mg/dL"):
    return P(UNITS, base)


def date(base="2026-03-14T09:30:00"):
    return P(DATES, base)


def code(base="2345-7"):
    return P(CODES, base)


def kind(base="lab"):
    return P(KINDS, base)


def value(pool=NAMES, base="Glucose"):
    """Any value a field of an importer can hold."""
    text = P(pool, base).text

    def make(rng):
        return rng.choice((lambda: text(rng), lambda: text(rng), lambda: None, lambda: rng.choice(NUMBERS),
                           lambda: rng.randint(-10 ** 6, 10 ** 6), lambda: round(rng.uniform(-1e4, 1e4), rng.randint(0, 6)),
                           lambda: rng.uniform(-1, 1) * 10.0 ** rng.randint(-12, 24), lambda: rng.random() < .5,
                           lambda: [text(rng), rng.randint(0, 9)], lambda: {text(rng): rng.random()}))()
    return P(pool, base, VALUES, make)


def chosen(*options):
    """One of a few values."""
    return P(None, options[0], list(options), lambda rng: rng.choice(options))


def when(base="2026-03-14T09:30:00+00:00"):
    """An aware time, as ISO text."""
    def make(rng):
        zone = datetime.timezone(datetime.timedelta(minutes=rng.choice((0, 60, -300, 330, 345, -720, 840))))
        return (datetime.datetime(1900, 1, 1, tzinfo=zone) +
                datetime.timedelta(microseconds=rng.randrange(200 * 365 * 86400) * 10 ** 6 +
                                   rng.choice((0, 1, 500000, 999999)))).isoformat()
    fixed = [base, "2026-03-14T23:59:59.999999-07:00", "2026-03-14T00:00:00.000001+05:45", "1969-12-31T23:59:59+00:00",
             "0999-01-02T03:04:05+00:00"]
    return P(None, base, fixed, make)


def number(base=1):
    return P(None, base, [0, 1, -1, 2 ** 31, 10 ** 30], lambda rng: rng.randint(-5, 10 ** 6))


def as_hex(base="made up"):
    """Bytes, as hex: the fixed texts' own bytes, and seeded ones."""
    def encode(t):
        return t.encode("utf-8", "surrogatepass").hex()
    fixed = [encode(t) for t in TEXTS if t is not None] + ["00", "ff00" * 4096]
    return P(None, encode(base), fixed, lambda rng: rng.randbytes(rng.randint(0, 200)).hex())


# a FHIR value as the importer reads it: a fraction is fhir.Decimal, which keeps the file's own digits (given here as
# text), a whole number an int; a float never comes from a file
DECIMALS = ["5.0", "2.50", "1234567.5", "1E5", "-0.0", "1e-7", "1e16", "0.1000", 5, None]
SOURCES = ["https://one.example/fhir#request-1", "urn:example:records"]
FULL_URLS = ["https://two.example/fhir/Observation/a1", "urn:uuid:11111111-2222-3333-4444-555555555555"]


def _fraction(rng):
    return rng.choice((None, rng.randint(-5, 10 ** 7), f"{rng.randint(-999, 10 ** 7)}.{rng.randint(0, 9999):0{rng.randint(1, 4)}}",
                       f"{rng.randint(1, 9)}{rng.choice('eE')}{rng.randint(-8, 17)}"))


def _resource(rt, rid, ident, t, when, c, text, v, comparator, source, url, mixed):
    """resource_key's arguments: a resource with the fields it reads."""
    r = {"resourceType": rt, "id": rid,
         "identifier": None if rid is None and ident is None else [{"system": "urn:x", "value": ident}],
         "code": {"coding": [{"system": "http://loinc.org", "code": c}], "text": text},
         "valueQuantity": {"value": S.fhir.Decimal(v) if isinstance(v, str) else v, "unit": "mg/dL"}}
    r[when] = {"start": t} if when == "effectivePeriod" else t
    if comparator:
        r["valueQuantity"]["comparator"] = comparator
    if source:
        r["meta"] = {"source": source}
    if url:
        r["_fullUrl"] = url
    return [r, mixed]


# the times Health Auto Export writes, a 12-hour clock's narrow space among them
STARTS = ["2026-03-14 08:00:00 +0100", "2026-03-14 8:00:00\u202fAM +0100", "2026-03-14 8:00:00 PM -0530",
          "2026-03-14T08:00:00Z", "2026-03-14T08:00:00+05:45", ""]


# the kinds of record typed in by hand whose builder makes a key (manual_items.FIELDS)
TYPED = ("visit", "stay", "procedure", "imaging", "study", "med", "rx", "problem", "immunization", "claim", "payment",
         "upcoming", "workout", "document")


def _typed_extra():
    """Every kind with each probe in the fields its key is made of."""
    plain = ("Office visit", "Lakeside Clinic", "Dr. Rivera")
    return [_item(kind, *(text or "" if i == at else p for i, p in enumerate(plain)), "2026-03-14", "09:30", "12.50")
            for kind in TYPED for at in range(3) for text in PROBES[1:]] + \
        [_item("claim", *plain, "2026-03-14", "", amount) for amount in ("1,234.50", "1 234", "12,5000", "-5", "abc")] + \
        [_item("visit", *plain, "13/45/2026", "09:30", "1"), _item("problem", "", "x", "y", "2026-03-14", "", "1"),
         _item("problem", "", "x", "y", "13/45/2026", "", "1"), _item("problem", *plain, "13/45/2026", "", "1")] + \
        [_item("payment", *plain, "2026-03-14", "", amount) for amount in ("1e3", "+5", "5.", "($5.00)", "12,50")] + \
        [_item("stay", *plain, "2026-03-14", "09:30", "1", discharge="2026-03-17"),
         _item("stay", *plain, "2026-03-14", "09:30", "1", discharge="2026-03-14", discharge_time="09:30"),
         _item("claim", "X-ray", *plain[1:], "2026-03-14", "", "12.50"),
         _item("claim", *plain, "2026-03-14", "", "12.50", title=""),
         _item("rx", *plain, "2026-03-14", "", "12.50", owe=""), _item("rx", *plain, "2026-03-14", "", "0"),
         _item("payment", *plain, "2026-03-14", "", "12.50", file="Scan 2.PDF"),
         _item("problem", *plain, "2026-03-14", "", "1", since=""), _item("upcoming", *plain, "2026-03-14", "12:00", "1"),
         _item("workout", *plain, "2026-03-14", "09:30", "1", minutes="30.5")]


# keys about a day, and near ones: preview.day_key's pattern, with another script's digits and what may follow the day
DAYS = ["2026-03-14", "2026-3-4", "\u0662\u0660\u0662\u0666-\u0660\u0663-\u0661\u0664", "\uff12026-03-14", ""]
DAY_KEYS = [f"{source}:labitem:2026-03-14|x" for source in ("", "a|b", "a:b")] + \
           [f"fhir:{scope}:2026-03-14" for scope in ("labitem", "labday", "lab")] + \
           [f"fhir:labday:{day}" for day in DAYS] + [f"fhir:labday:2026-03-14{tail}" for tail in ("", "|x", "\n", "5")]


def _day_scoped(rng):
    return (f"{rng.choice(('fhir', 'carespace', '', 'a:b', ' '))}:{rng.choice(('labitem', 'labday', 'document'))}:"
            f"{rng.choice(DAYS)}{rng.choice(('', '|x', '|', chr(10), 'x'))}")


# a kind, a time and a title that a key would take differently if the text were composed or folded first
AS_WRITTEN = [["lab", "Cafe\u0301", "Glucose"], ["lab", "IBUPROFEN\u0130500", "Glucose"], ["lab", ["14", 0], "Glucose"]]


class Args:
    """A function's arguments: build(one value of each part) is the argument list."""

    def __init__(self, *parts, build=None, extra=(), main=None):
        self.parts, self.build, self.extra = parts, build or (lambda *v: list(v)), extra
        # the argument every fixed input goes into: the first of free text, unless another says more about the function
        self.less = 1   # an entry that is one plain hash takes a part of the seeded inputs: the keys are kept small
        self.main = main if main is not None else next(
            (i for i, p in enumerate(parts) if p.fixed is TEXTS or p.fixed is VALUES), None)

    def fixed(self, i):
        """The fixed inputs argument i is tried with."""
        fixed = self.parts[i].fixed
        if i == self.main or (fixed is not TEXTS and fixed is not VALUES):
            return fixed
        return PROBES if fixed is TEXTS else [*PROBES, *VALUES[len(TEXTS):]]

    def rows(self, count, rng):
        yield from self.extra() if callable(self.extra) else self.extra   # whole argument lists: what one part changed at a time doesn't come to
        for i in range(len(self.parts)):
            for fixed in self.fixed(i):
                values = [p.base for p in self.parts]
                values[i] = fixed
                yield self.build(*values)
        if not self.parts:
            yield self.build()
            return
        # every argument awkward at once, each with a value of its own: two taken for each other, or one of them read
        # as written where it shouldn't be, shows. A field of any value also as a list and as a dict of such texts
        free = [i for i, p in enumerate(self.parts) if p.fixed is TEXTS or p.fixed is VALUES]
        for shapes, kinds in ((("text",), (TEXTS, VALUES)), (("list",), (VALUES,)), (("dict",), (VALUES,)),
                              (("number",), (VALUES,)), (("number", "list"), (VALUES,)), (("list", "number"), (VALUES,))):
            values = [p.base for p in self.parts]
            for i in free:
                if self.parts[i].fixed in kinds:
                    text = f" \x1c\u00a0Stra\u00dfe  {i} \u0130 Cafe\u0301\u200b\x1f "
                    shape = shapes[i % len(shapes)]
                    values[i] = {"text": text, "list": [text, i], "dict": {"a": text}, "number": {str(i): i}}[shape]
            if values != [p.base for p in self.parts]:
                yield self.build(*values)
        for _ in range(count // self.less):
            yield self.build(*[p.make(rng) for p in self.parts])


def few(rng_part, most=4):
    """A list of up to `most` of a part, each fixed input in it once."""
    def make(rng):
        return [rng_part.make(rng) for _ in range(rng.randint(0, most))]
    apart = [f"\x1c\u00a0Stra\u00dfe  {i} \u0130 Cafe\u0301\u200b\x1f" for i in range(most)]
    return P(None, [rng_part.base], [[f] for f in rng_part.fixed] + [[], [rng_part.base, rng_part.base], apart], make)


def _long(i):
    """A text a port changes by folding, trimming, cutting or escaping it, one of its own for each i."""
    return f" \x1c STRA\u00df \U0001f600 \\ {i} " + "Ab " * 20


def _held_text(base, i):
    """A text a column holds, never None."""
    return P(NAMES, base, [*PROBES[1:], _long(i)])


def _texts(build, *parts, more=()):
    """Args(*parts, build=build), with one more row that has a long text of its own in each part that takes any."""
    long = build(*[_long(i) if p.fixed is TEXTS else p.base for i, p in enumerate(parts)])
    return _part(Args(*parts, build=build, extra=[long, *more]))


def _part(args, less=4):
    """args, with one seeded input in less."""
    args.less = less
    return args


# ---------------------------------------------------------------- the server's functions

S = types.SimpleNamespace()   # the server's modules, once setup() has them
_work = None


def setup(code_root):
    """Import the server from code_root, its folders in a temporary one, its pepper and data key made up."""
    global _work
    if _work:
        return
    _work = tempfile.TemporaryDirectory(prefix="rec-keys-")
    data = _work.name
    for var in list(os.environ):   # nothing of the caller's own settings reaches the server or the receiver
        if var.startswith("SANGUITY_") or var in ("PORT", "DATA", "KEYS_FILE", "SECRET_FILE"):
            del os.environ[var]
    for var, leaf in (("SANGUITY_DATA", ""), ("SANGUITY_BUILD", "build"), ("SANGUITY_RECORDS", "records"),
                      ("SANGUITY_WATCH_FILE", "watch/daily.json"), ("SANGUITY_WATCH_KEYS", "watch-keys"),
                      ("SANGUITY_WATCH_STORE", "watch"), ("SANGUITY_BACKUPS", "backups"), ("SANGUITY_LEGACY_WWW", "www"),
                      ("SANGUITY_KEY_FILE", "key"), ("DATA", ""), ("KEYS_FILE", "receiver-keys"), ("SECRET_FILE", "secret")):
        os.environ[var] = os.path.join(data, leaf) if leaf else data
    os.environ["TZ"] = "UTC"
    time.tzset()
    sys.path.insert(0, os.path.abspath(code_root))
    import importlib
    for module in ("apple_health", "carespace", "ccda", "csv_labs", "epic_mychart", "fhir", "payments_ofx", "pdf_labs",
                   "_claims", "_payments", "common"):
        setattr(S, module, importlib.import_module(f"server.importers.{module}"))
    for module in ("backup", "calendar", "config", "crossmatch", "crypto", "csvmap", "cycle", "doc_sha", "doccat", "ecg",
                   "edits", "emergency", "family", "fhir_export", "jobs", "labmap", "lookmarks", "main", "manual_items",
                   "medications", "milestones", "notify", "offsite_jobs", "oop", "phone_backup", "phone_damage",
                   "phone_meds", "phone_move", "phone_reminders", "phone_review", "phone_taking", "phone_type",
                   "phone_words", "preview", "records", "rowprint", "security", "series", "settings", "stale",
                   "unitchoices", "units", "uploads"):
        setattr(S, module, importlib.import_module(f"server.{module}"))
    S.receiver = importlib.import_module("watch.receiver")
    S.security.set_pepper(PEPPER)
    ring, key_id = S.crypto.keyring, S.crypto._key_id(DATA_KEY)
    ring._keys, ring._current = {key_id: DATA_KEY}, DATA_KEY


def _time(text):
    return datetime.datetime.fromisoformat(text)


def _file(hexed, function):
    path = os.path.join(_work.name, "bytes")
    with open(path, "wb") as f:
        f.write(bytes.fromhex(hexed))
    return function(path)


def _bundle(pid, created):
    return S.fhir_export.Bundle({"pid": pid, "created": created}, None)


def _rid(pid, created, rtype, parts, times):
    b = _bundle(pid, created)
    return [b.patient, *(b.rid(rtype, *parts) for _ in range(times))]


def _claim_keys(source, pairs):
    key = S._claims.claim_keys(source, [tuple(p) for p in pairs])
    return [key(cid, day) for cid, day in pairs]


def _idkey(ids):
    ccda = S.ccda
    el = ccda.ET.Element("{urn:hl7-org:v3}entry")
    for root, ext, null in ids:
        ccda.ET.SubElement(el, "{urn:hl7-org:v3}id",
                           {k: v for k, v in (("root", root), ("extension", ext), ("nullFlavor", null)) if v is not None})
    return ccda._idkey(el)


def _letters(letters):
    keys = []
    out = types.SimpleNamespace(add=lambda *a, key=None, **k: keys.append(key), warnings=[])
    S.epic_mychart._letters(out, letters)
    return keys


def _payment_keys(source, rows):
    keys = S._payments.Keys(source)
    return [keys(*row) for row in rows]


def _rule_key(source, kind, title):
    """The key edits.add_batch keeps a rule for new imports under: the function itself, its look-up and its writes
    replaced."""
    edits, kept, shown = S.edits, [], {"k": kind, "title": title}
    cursor = types.SimpleNamespace(fetchall=lambda: [])
    db = types.SimpleNamespace(execute=lambda *a: cursor, executemany=lambda *a: None)
    with mock.patch.multiple(edits, similar=lambda *a: {"items": [], "source": source, "label": "", "event": shown},
                             add=lambda *a, **k: (1, shown), target_hash=lambda key: "",
                             _insert=lambda db, pid, uid, action, key, value: kept.append(key)):
        edits.add_batch(db, 1, 1, "kind", 1, k="visit", rule=True)
    return kept[0]


def _workout(w):
    """The key Store._hae_workout files a workout of Health Auto Export's under; None for one it doesn't take."""
    rows = []
    S.receiver.Store._hae_workout(None, types.SimpleNamespace(execute=lambda sql, row: rows.append(row)), w)
    return rows[0][0] if rows else None


def _env_hash(token):
    """What notify._env_origin keeps of the environment's token when it claims it for a server."""
    kept = []
    with mock.patch.object(S.notify, "origin", lambda u=None: "https://ntfy.example"), \
            mock.patch.object(S.notify.dbm, "meta_get", lambda db, k: None), \
            mock.patch.object(S.notify.dbm, "meta_set", lambda db, k, v: kept.append(v)):
        S.notify._env_origin(None, token, claim=True)
    return json.loads(S.crypto.dec(kept[0]))["hash"]


def _unique(module):
    def call(records):
        out = getattr(S, module)._Out()
        return [out.unique(*r) for r in records]
    return call


def _epic_series(series):
    out = types.SimpleNamespace(labs={name: {"unit": unit, "pts": [], "txt": [], "code": code, "apart": False}
                                      for name, unit, code in series},
                                panel_votes=collections.defaultdict(collections.Counter))
    return {"series": [[s["name"], s["key"]] for s in S.epic_mychart._series_list(out)]}


def _csv_build(results):
    built = S.csv_labs.build(results)
    return {"events": [[e["title"], e["key"]] for e in built["events"]],
            "series": [[s["name"], s["key"]] for s in built["labs"]]}


def _phones_profiles(people):
    """What a phone's app is told of the profiles (main._phones_profiles): the table's rows and what's beside them given."""
    db = types.SimpleNamespace(execute=lambda *a: types.SimpleNamespace(fetchone=lambda: (0,)))
    with mock.patch.object(S.phone_damage, "people", lambda db: ([tuple(p) for p in people], False)), \
            mock.patch.object(S.main.watch_store, "has", lambda db, pid: False):
        return [[p["id"], p["name"], p["made"]] for p in S.main._phones_profiles(db)[0]]


def _milestones(given):
    with mock.patch.object(S.milestones, "_set", lambda db, pid: given):
        return S.milestones._as_given(None, 1)


def _held(profiles, events, users=(), jobs=()):
    """phone_backup._held of a database that has these rows."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE profiles(id, name)")
        db.execute("CREATE TABLE events(profile_id, title, amount)")
        db.execute("CREATE TABLE users(id, name)")   # no profile's
        db.execute("CREATE TABLE jobs(profile_id, title)")   # not counted
        db.executemany("INSERT INTO profiles VALUES(?, ?)", profiles)
        db.executemany("INSERT INTO events VALUES(?, ?, ?)", events)
        db.executemany("INSERT INTO users VALUES(?, ?)", users)
        db.executemany("INSERT INTO jobs VALUES(?, ?)", jobs)
        return S.phone_backup._held(db)
    finally:
        db.close()


def _stamp(bare, others, rows):
    with mock.patch.multiple(S.phone_move, bare=lambda db, pid: bare, _others=lambda db, pid: others,
                             _set_rows=lambda db, pid: rows):
        return S.phone_move.stamp(None, 1)


def _coming(pid, at, backup):
    """The ids and moments of the reminders (phone_reminders.coming), a dose of profile pid and a backup's given."""
    r = S.phone_reminders
    with mock.patch.object(S.phone_damage, "people", lambda db: ([(pid, "Alex", None)], False)), \
            mock.patch.multiple(r, _doses=lambda *a: ([(pid, at)], False, [(pid, at)]),
                                _backup=lambda db, now: backup, _backup_due=lambda db, now: backup):
        got = r.coming(None, 1)
    return {k: [[x["id"], x["at"]] for x in got[k]] for k in ("reminders", "due")}


def _copied(path):
    return list(S.phone_words._copied(S.crypto.enc(path), io.BytesIO(), lambda: True))


# the fields resource_key takes a time and a code from, listed here and not read from the server: a name it drops later
# still gets its row, which then comes out otherwise
TIMES = ("effectiveDateTime", "effectiveInstant", "issued", "authoredOn", "dateWritten", "dateAsserted",
         "onsetDateTime", "recordedDate", "dateRecorded", "date", "created", "indexed", "occurrenceDateTime",
         "performedDateTime", "whenHandedOver", "whenPrepared", "start", "started")
CODED = ("code", "medicationCodeableConcept", "type", "vaccineCode", "procedureCode")
PERIODS = ("effectivePeriod", "period", "onsetPeriod")


def _resources():
    """Resources as whole arguments, mostly with no id: the identifier and hash keys, and what each is made of."""
    loinc = {"system": "http://loinc.org", "code": "2345-7"}

    def obs(**more):
        return [{"resourceType": "Observation", "code": {"coding": [loinc]}, "effectiveDateTime": "2026-03-14", **more}, False]
    return [obs(effectiveDateTime="2026-03-14T09:30Z"), obs(effectiveDateTime="2026"), obs(valueString="Neg"),
            obs(valueInteger=7), obs(valueCodeableConcept={"text": "Positive"}),
            obs(valueRange={"low": {"value": 1, "unit": "mg"}, "high": {"value": 2}}),
            obs(valueRatio={"numerator": {"value": 1}, "denominator": {"value": 128}}),
            [{"resourceType": "Immunization", "occurrenceDateTime": "2026-03-14",
              "vaccineCode": {"coding": [{"system": "http://hl7.org/fhir/sid/cvx", "code": "140"}]}}, False],
            obs(code={"coding": [loinc, {"code": "GLU"}]}), obs(identifier=[{"use": "x"}, {"value": "1"}]),
            obs(identifier=[{"system": "urn:X", "value": "1"}]), obs(id=" Ab-1 "),
            obs(code={"coding": [{"system": "urn:b", "code": "2"}, {"system": "urn:a", "code": "1"}]}),
            [{"resourceType": "Observation", "issued": "2026-03-15", "effectiveDateTime": "2026-03-14"}, False],
            [{"resourceType": "Observation", "type": {"text": "Other"}, "code": {"text": "Glucose"}}, False],
            obs(valueRange={"high": {"value": 2, "unit": "mg"}}), obs(effectiveDateTime="2026-02-30"),
            obs(code={"coding": [{"display": "Blood sugar"}], "text": "Glucose"})] \
        + [[{"resourceType": "Encounter", name_: "2026-03-14"}, False] for name_ in TIMES] \
        + [[{"resourceType": "Encounter", name_: {"start": "2026-03-14"}}, False] for name_ in PERIODS] \
        + [[{"resourceType": "Procedure", name_: {"coding": [loinc]}}, False] for name_ in CODED]


def _result(test, unit, loinc):
    return {"t": "2026-03-14T12:00:00", "test": test, "reported": "5.4", "unit": unit, "panel": "", "lab": "", "range": "",
            "kept": "", "flag": "", "x": 5.4, "lo": None, "hi": None, "loinc": loinc}


def _own_keys(keys, have):
    data = {"outOfPocket": {"payments": [{"key": k} for k in keys]}}
    S.manual_items.own_payment_keys(data, have)
    return [p["key"] for p in data["outOfPocket"]["payments"]]


def _typed(item):
    """The keys a record typed in by hand is kept under (manual_items.read): its own, then a receipt's."""
    got = S.manual_items.read(1, item, {}, set(), lambda upload, file: (("stored", "pdf"), None))
    parts = got["parts"] or {}
    rows = [e["event"] for e in parts.get("events", [])] + [r for k in ("upcoming", "workouts", "payments", "problems")
                                                            for r in parts.get(k, [])]
    keys = [got.get("ident"), *(r.get(k) for r in rows for k in ("key", "receipt"))]
    return list(dict.fromkeys(k for k in keys if isinstance(k, str)))


def _item(kind, title, where, who, day, clock, amount, /, **over):
    """One typed record of a kind with every field a builder makes its key from, no two that a kind reads alike: a port
    that takes one for another changes the key. A blank text stays as it is."""
    def of(field, text):
        return f"{field} {text}" if text and text.strip() else text
    rx = kind == "rx"
    return [{"kind": kind, "title": title, **{f: of(f, title) for f in ("name", "drug", "vaccine", "payee", "provider",
                                                                       "activity")},
             "where": where, **{f: of(f, where) for f in ("pharmacy", "site")},
             "who": who, **{f: of(f, who) for f in ("instructions", "dose", "claim")},
             "date": day, "admit": day, "start": day, "since": day, "discharge": "2026-03-17", "time": clock,
             "admit_time": clock, "discharge_time": "16:45" if clock else "", "billed": "20.00" if rx else amount,
             "amount": amount, "owe": amount if rx else "3.10", "minutes": "30", "upload": "1", "file": "r.pdf", **over}]


def _claim_key(source, tries):
    claims = S._claims.Claims(source)
    return [claims.key(*candidates) for candidates in tries]


def _recording(path):
    """A function of the server by its dotted name in S, looked up when called (S is filled by setup())."""
    def call(*args):
        got = S
        for part in path.split("."):
            got = getattr(got, part)
        return got(*args)
    return call


def _to(path, *parts, **shape):
    return _recording(path), Args(*parts, **shape)


def _hashed(path, *bases, **shape):
    """The fields a hash key is made of, each any value."""
    return _to(path, *(value(base=b) for b in bases), **shape)


def _event(k, t, title, key):
    return [dict(k=k, t=t, title=title, key=key)]


def _series(key, test, u, t, number, shown):
    return [dict(key=key, name=test, unit=u), [t, number, None, None, "", shown]]


FIELDS = ("visit", "2026-03-14", "Office visit", "Lakeside Clinic")
MANIFEST = P(None, {"files": {"records.db": "ab" * 32}, "version": 3},
             [{t if t is not None else "": t, "files": {}, "seal": "x"} for t in TEXTS] + [{"n": v} for v in NUMBERS],
             lambda rng: {name().make(rng): value().make(rng), "files": {name().make(rng): "cd" * 32}})

# a test's name of its own, long and with spaces at its ends
LONG_ASKED = " " + "\u00c9" * 40 + " "

# name: (the function, its arguments). The name's last part before the dot is the module.
TABLE = {
    # source keys without a secret
    "fhir.hkey": _hashed("fhir.hkey", *FIELDS, extra=[[HUGE, *FIELDS[1:]]]),
    "fhir.resource_key": _to(
        "fhir.resource_key", chosen("Observation", "Condition", None), chosen(None, "a1"), value(CODES, None), date(),
        chosen("effectiveDateTime", "effectivePeriod"), code(), name(), P(None, "5.4", DECIMALS, _fraction),
        chosen(None, "<", ">="), chosen(None, *SOURCES), chosen(None, *FULL_URLS), chosen(False, True), build=_resource,
        extra=lambda: _resources() + [_resource("Observation", "a1", None, "2026-03-14", "effectiveDateTime", "2345-7", "Glucose", "5.4", None,
                         source, url, True) for source, url in ((SOURCES[0], None), (None, FULL_URLS[0]), (SOURCES[1], FULL_URLS[0]), (None, None),
                                         (None, FULL_URLS[1]))]
        + [_resource("Observation", None, None, t, "effectiveDateTime", "2345-7", "Glucose", 12345678, None, None, None,
                     False) for t in ("2026-03", "2026-03-14", "2026-03-14Z", "2026-03-14 and after")]
        + [_resource("Observation", None, None, "2026-03-14", when, "2345-7", "Glucose", v, comparator, None, None, False)
           for when in ("effectiveDateTime", "effectivePeriod") for v in DECIMALS for comparator in (None, "<")]),
    "ccda._idkey": (_idkey, Args(code("2.16.1"), code("7"), chosen(None, "UNK"),
                                 build=lambda root, ext, null: [[[root, ext, null], ["2.16.2", None, None]]])),
    "ccda._hkey": _hashed("ccda._hkey", *FIELDS),
    "epic_mychart._hkey": _hashed("epic_mychart._hkey", *FIELDS),
    "epic_mychart._letters": (_letters, Args(
        date(), name("Primary Care"), name("Dear Alex, your results are in and look fine."),
        build=lambda t, dep, body: [dict(departments={"d": dict(name=dep)},
                                            letters=[dict(dateISO=t, depId="d", detail=dict(bodyHTML=body))])],
        extra=[[{"departments": {}, "letters": [{"dateISO": "2026-03-04", "detail": {"bodyHTML": "x"}}]}]])),
    "pdf_labs._hkey": _hashed("pdf_labs._hkey", "panel", "2026-03-14", "CBC"),
    "pdf_labs._sha16": (lambda h: _file(h, S.pdf_labs._sha16), Args(as_hex())),
    "carespace.hkey": _hashed("carespace.hkey", *FIELDS),
    "_claims.hkey": _to("_claims.hkey", name("claims_csv"), value(base="2026-03-14"), value(base="Lakeside"), value(base=12.5)),
    "_claims.claim_keys": (_claim_keys, Args(name("claims_csv"), name("C100"), date("2026-03-14"), name("C100"),
                                             date("2026-04-01"),
                                             build=lambda source, a, d, b, e: [source, [[a, d], [b, e], [a, e]]])),
    "_payments.Keys": (_payment_keys, Args(
        name("payments_csv"), value(base="2026-03-14"), value(base="Pharmacy"), value(base="12.50"),
        build=lambda source, d, payee, amount: [source, [[d, payee, amount], [d, payee, amount], [d, payee]]])),
    "manual_items._hkey": _hashed("manual_items._hkey", *FIELDS),
    "oop._h": _hashed("oop._h", *FIELDS),
    "oop.payment_key": _to("oop.payment_key", chosen(None, "pay:1"), value(base="2026-03-14"), value(base="Pharmacy"),
                           value(MONEY, 12.5), value(base="Card"), value(base="copay"),
                           build=lambda key, d, payee, amount, account, memo: [
                               dict(key=key, d=d, payee=payee, amount=amount, account=account, memo=memo)],
                           extra=[[{"key": " Pay:1 ", "d": "2026-03-14", "payee": "Pharmacy", "amount": 12.5}]]),
    "csv_labs._key": _to("csv_labs._key", date(), name(), name("5.4"), unit(),
                         build=lambda t, test, reported, u: [{"t": t, "test": test, "reported": reported, "unit": u}]),
    "csv_labs._identity": _to("csv_labs._identity", date(), name(), name("5.4"), unit(),
                              build=lambda t, test, reported, u: [{"t": t, "test": test, "reported": reported, "unit": u}]),
    "csv_labs.even_header": _to("csv_labs.even_header", name("Test Name")),
    "apple_health.workout_key": (lambda start, end, hk: S.apple_health.workout_key(_time(start), _time(end), hk),
                                 Args(when(), when("2026-03-14T10:00:00+00:00"), name("HKWorkoutActivityTypeRunning"))),
    "ecg.key": (lambda k, start: S.ecg.key(k, _time(start)), Args(name("ecg"), when())),
    "receiver.hae_dose": _to(
        "receiver.hae_dose", name("Lisinopril"), name(None), chosen(*STARTS), value(DATES, "2026-03-14 08:00:00 +0100"),
        name("Taken"), value(MONEY, 1), name("tablet"),
        build=lambda drug, nick, start, sched, status, dose, units: [
            {"displayText": drug, "nickname": nick, "start": start, "scheduledDate": sched, "status": status, "dosage": dose,
             "units": units}],
        extra=[[{**drug, "start": start, "status": "Taken"}] for start in STARTS
               for drug in ({"displayText": "Lisinopril"}, {"nickname": "Water pill \u00e9"},
                            {"displayText": "\u00c9\u0130\U00010400 " * 101}, {"displayText": "\u00e9" * 301})]),
    "receiver.Store._hae_workout": (_workout, Args(
        name("Outdoor Run"), chosen(*STARTS), chosen("2026-03-14 09:00:00 +0100", "2026-03-14T09:00:00Z"),
        build=lambda sport, start, end: [{"name": sport, "start": start, "end": end}])),
    "family.entry_key": _to("family.entry_key", chosen(None, "fam:1"), name("Mother"), value(base="Ann"), value(base=61),
                            build=lambda key, relation, who, age: [dict(key=key, relation=relation, name=who, age=age,
                                                                           ver=2, imp=7)],
                            extra=[[{"key": " Fam:1 ", "relation": "Mother", "name": "Ann", "age": 61}]]),
    "emergency._key": _to("emergency._key", name("allergies"), name("Penicillin")),
    "edits.content_key": _to("edits.content_key", value(KINDS, "lab"), value(DATES, "2026-03-14T09:30:00"), value(), extra=AS_WRITTEN),
    "edits.day_key": _to("edits.day_key", value(KINDS, "lab"), value(DATES, "2026-03-14T09:30:00"), value(), extra=AS_WRITTEN),
    "edits.keys_of": _to("edits.keys_of", chosen(None, "a:1", " "), kind(), date(), name(), build=lambda key, k, t, title: _event(k, t, title, key),
                         extra=[_event(k, t, title, None) for k, t, title in AS_WRITTEN]
                         + [_event("lab", "2026-03-14", "Glucose", " A:1 ")]
                         # a corrected event: found by what it was imported as, or by the keys it was stored under
                         + [[{"k": "visit", "t": "2026-03-14", "title": "New", **more}]
                            for more in ({"orig": {"k": "stay", "title": "Old"}}, {"_keys": ["A:1"]})]),
    "preview.day_key": _to("preview.day_key", P(None, "fhir:labitem:2026-03-14|x", [*TEXTS, *DAY_KEYS], _day_scoped)),
    # what the pepper keys
    "records._hash": (lambda key: S.records._hash(S.records._key_secret(None), key), Args(value(base="fhir:Observation/1"), extra=[[HUGE]])),
    "records.key_hashes": (lambda keys: S.records.key_hashes(None, keys), Args(few(value(base="fhir:Observation/1")))),
    "doccat.key_hash": (lambda key: S.doccat.key_hash(None, key), Args(value(base="fhir:DocumentReference/1"))),
    "doccat.canon": _to("doccat.canon", name("event"), value(base="fhir:Observation/1"),
                        build=lambda t, key: [{"type": t, "key": key}]),
    "doccat.rec_hash": (lambda ref: S.doccat.rec_hash(None, ref),
                        Args(name("event"), value(base="fhir:Observation/1"), build=lambda t, key: [{"type": t, "key": key}])),
    "doc_sha.of_bytes": (lambda h: S.doc_sha.of_bytes(None, bytes.fromhex(h)), Args(as_hex())),
    "doc_sha.of_file": (lambda h: _file(h, lambda p: S.doc_sha.of_file(None, p)), Args(as_hex())),
    "calendar._uid": (lambda pid, ident: S.calendar._uid(S.calendar._uid_secret(None), pid, ident),
                      Args(number(), name("dose:7:2026-03-14"))),
    "notify._refill_tag": (lambda key: S.notify._refill_tag(None, key), Args(value(base="lisinopril"))),
    "edits.target_hash": _to("edits.target_hash", name("fhir:Observation/1")),
    "oop.target_hash": _to("oop.target_hash", name("pay:h:0123456789abcdef")),
    "crossmatch.point_key": _to("crossmatch.point_key", chosen(None, "loinc:2345-7", " "), name(), unit(), date(),
                                chosen(5.4, 5.0, 5, None), value(MONEY, None), build=_series,
                                extra=[[{"key": key, "name": "Glucose (mg/dL)", "unit": "mg/dL", **more},
                                        ["2026-03-14", 5.4, None, None, "", ""]]
                                       for key, more in ((" csv:Glucose|mg/dL ", {}), (None, {"unitAsk": {"test": "Glucose"}}),
                                                         (None, {"unitAsk": {"test": LONG_ASKED}}))]),
    "crossmatch.keys_for": _to("crossmatch.keys_for", name("pt\x1fa"), value(base=1), name("pt\x1fb"), value(base=2),
                               build=lambda ka, ia, kb, ib: [ka, ia, kb, ib],
                               extra=[["pt\x1fa", a, "pt\x1fa", b] for a, b in (({"a": "x"}, {"0": 1}), ({"0": 1}, {"a": "y"}),
                                                                             (["x", 1], ["y", 2]), (1, 2),
                                                                             ("x", ["y", 2]), (["x", 1], "y"))]),
    "crossmatch.pair_hash": _to("crossmatch.pair_hash", name("pt\x1fa"), name("pt\x1fb")),
    "labmap.lookup": _to("labmap.lookup", name("csv_labs"), name(), unit(), code(), chosen(None, 1, 42)),
    "unitchoices.lookup": _to("unitchoices.lookup", name(), value(CODES, "2345-7"), unit(),
                              extra=[["n" * 100, None, "mg/dL"], [" Stra\u00dfe ", None, "mg/dL"]]),
    "csvmap.lookup": _to("csvmap.lookup", few(name("Test Name")), name("Result"), build=lambda some, h: [[*some, h]],
                        extra=[[["a", "b", "c", "d", "n" * 100]]]),
    "lookmarks.ref": _to("lookmarks.ref", name("date"), value(base="fhir:Observation/1"), value(base="2026-03-14")),
    "lookmarks.target": _to("lookmarks.target", chosen("event", "result", "payment"), name("a:1"), chosen(None, "b:2"),
                            extra=[["result", "A:1", " B:2 "]]),
    "payments_ofx.lookup": _to("payments_ofx.lookup", chosen("0f" * 32, "A0" * 32), name("011000015"), name("123456789")),
    "jobs._account_key": (lambda pid: S.jobs._account_key(None, pid), Args(number())),
    "uploads._key": _to("uploads._key", number(), name("Export/Labs.csv")),
    "crypto.keyed_name": _to("crypto.keyed_name", name("documents/a.pdf")),
    "fhir_export.Bundle.rid": (_rid, Args(number(), name("2026-01-02 03:04:05"), name("Observation"), value(base="fhir:Observation/1"),
                                          chosen(2, 1, 4), build=lambda pid, created, rtype, key, times: [pid, created, rtype, [key], times])),
    "fhir_export.Bundle.party": (lambda pid, created, rtype, who, more: _bundle(pid, created).party(rtype, who, **more),
                                 Args(number(), name("2026-01-02 03:04:05"), chosen("Practitioner", "Organization", "Device"),
                                      name("Dr. Rivera"), name("Watch"),
                                      build=lambda pid, created, rtype, who, app: [pid, created, rtype, who, {"app": app}])),
    # the names the records give a test and a unit, which the keys above are made of
    "common.name_norm": _to("common.name_norm", name(), extra=[[HUGE]]),
    "common.unit_ident": _to("common.unit_ident", unit()),
    "common.unit_norm": _to("common.unit_norm", unit()),
    "common.unit_key": _to("common.unit_key", unit()),
    "common.unit_split": _to("common.unit_split", unit()),
    "common.unit_for": _to("common.unit_for", chosen("CO2", "MCHC", "Glucose"), unit(), extra=[["MCHC", "%mg/dL"]]),
    "units.test_of": _to("units.test_of", name(), chosen(None, "Glucose"),
                         build=lambda test, asked: [{"name": test, **({"unitAsk": {"test": asked}} if asked else {})}],
                         extra=[[{"name": "Glucose (mg/dL)", "unitAsk": {"test": "Glucose"}}],
                                [{"name": "Glucose (mg/dL)", "unitAsk": {"test": LONG_ASKED}}]]),
    "medications.med_key": _to("medications.med_key", value(base="Lisinopril 10 mg tablet"),
                               extra=[["zolpidem 5 mg / amlodipine 10 mg"], ["TAB / A\U0001f600"], [["TAB / A\U0001f600", 5]],
                                      [{"\u2028|amlodipine 5 mg-benazepril 20 mg\n": 0.5}],
                                      ["Benazepril-amlodipine 5-20 mg"], ["Vitamin B-12 1000 mcg"]]),
    # keys composed where no upload case may reach them
    "edits.add_batch": (_rule_key, Args(value(base="Example Clinic"), value(KINDS, "lab"), value(base="Office visit"))),
    "_payments.clean": _to("_payments.clean", P(PAID, "Pharmacy 123456789"), chosen(60, 0, 4, 200)),
    "_payments.masked": _to("_payments.masked", P(PAID, "Check 123456789012")),
    "_payments.masked_account": _to("_payments.masked_account", P(PAID, "Checking 12345")),
    "ccda._Out.unique": (_unique("ccda"), Args(
        value(base="ccda:1.2^3"), value(base="2026-03-14"), value(base="Office visit"),
        build=lambda key, t, title: [[[key, t, "visit", title, ""]] * 3 + [[key, t, "lab", title, ""]]],
        extra=[[[["a", "x", "visit", "y", ""]] * 3 + [["a", ["z  ", 0], "lab", {"0": 1}, ""]]],
               [[["a", {"0": 1}, "visit", ["z  ", 0], ""]] * 3 + [["a", "x", "lab", "y", ""]]],
               [[["a", ["z  ", 0], "visit", "y", ""]] * 3 + [["a", {"0": 1}, "lab", ["y", 2], ""]]],
               [[["a", ["Cafe\u0301", 5], "visit", ["\u200b", 6], ""]] * 3 + [["a", ["Cafe\u0301", 1], "lab", ["y", 2], ""]]]])),
    "epic_mychart._Out.unique": (_unique("epic_mychart"), Args(
        value(base="epic-mychart:note/1"), value(base="2026-03-14"), value(base="Office visit"),
        build=lambda key, t, title: [[[key, t, "visit", title, ""]] * 3 + [[key, t, "lab", title, ""]]],
        extra=[[[["a", "x", "visit", "y", ""]] * 3 + [["a", ["z  ", 0], "lab", {"0": 1}, ""]]],
               [[["a", {"0": 1}, "visit", ["z  ", 0], ""]] * 3 + [["a", "x", "lab", "y", ""]]],
               [[["a", ["z  ", 0], "visit", "y", ""]] * 3 + [["a", {"0": 1}, "lab", ["y", 2], ""]]],
               [[["a", ["Cafe\u0301", 5], "visit", ["\u200b", 6], ""]] * 3 + [["a", ["Cafe\u0301", 1], "lab", ["y", 2], ""]]]])),
    "ccda._Out.series_key": _to("ccda._Out.series_key", name(None), code("2.16.840.1.113883.6.96"), code("123"),
                                name(""), build=lambda loinc, system, c, apart: [
                                    {"loinc": loinc, "code": None if c is None else [system, c], "apart": apart}]),
    "epic_mychart._series_list": (_epic_series, Args(
        name("Widget"), name("Gadget"), unit("mmol/L"), code("77"),
        build=lambda first, second, u, c: [[[first, "mg/dL", c], ["Sugar", "mg/dL", c], [second, u, c]]],
        extra=[[[["Glucose", "mg/dL", None], ["Glucose (mmol/L)", "mmol/L", None], ["GLU", "mg/dL", "9"]]]])),
    "csv_labs.build": (_csv_build, Args(
        name("Widget"), name("Gadget"), unit("mmol/L"), code("99999-9"),
        build=lambda first, second, u, c: [[_result(first, "mg/dL", c), _result("Sugar", "mg/dL", c), _result(second, u, c)]],
        extra=[[[_result("Glucose", "mg/dL", ""), _result("GLU", "mmol/L", ""), _result("Widget", "mg/dL", "")]],
               [[_result("Hemoglobin A1c\x1e", "mg/dL", "-91309^A"), _result("Sugar", "mg/dL", "-91309^A")]],
               [[_result("Glucose", "\x1cmg/ dL ", "2345-7"), _result("Glucose", "mg/dL", "2345-7"),
                 _result("Glucose", "mmol/L", "2345-7")]],
               [[_result("Glucose", "\u00b5g/dL", "2345-7"), _result("Glucose", "ug/dL", "2345-7"),
                 _result("Glucose", "mg/dL", "2345-7")]]])),
    "manual_items.read": (_typed, Args(
        chosen(*TYPED), name("Office visit"), name("Lakeside Clinic"), name("Dr. Rivera"),
        chosen("2026-03-14", "03/04/2026", "14/03/2026", "March 14, 2026", "2024-02-29"),
        chosen("", "09:30", "9:30 PM", "00:00", "12:00"), value(MONEY, "12.50"), build=_item, extra=_typed_extra)),
    "manual_items.own_payment_keys": (_own_keys, Args(
        value(base="manual:h:0123456789abcdef"), value(base="pay:1"),
        build=lambda a, b: [[a, a, b, a], [b]])),
    "_claims.Claims.key": (_claim_key, Args(
        name("claims_csv"), name("claims_csv:C1"), name("claims_csv:C1|2026-03-14"),
        build=lambda source, a, b: [source, [[a, b], [a, b], [a, b], [None, "", a]]])),
    # a row's version: recorded nowhere else, as the recording takes a rev elsewhere for random
    "stale.rev": _to("stale.rev", name("enc:made-up-body"),
                     chosen("2026-03-14T09:30:00+00:00", "2026-03-14T09:30:01+00:00", None), chosen(1, 0, None),
                     chosen(None, 0, 1), chosen((), ("remind", "paused")),
                     build=lambda body, changed, remind, paused, more: [
                         {"body": body, "changed": changed, "remind": remind, "paused": paused}, list(more)],
                     extra=[[{"body": "enc:made-up-body", "changed": "2026-03-14T09:30:00+00:00", "remind": 1, "paused": None},
                             ["remind", "paused"]]]),
    # stored prints that must match too
    "rowprint.of": _to("rowprint.of", name("body"), value(), value(base=5), chosen((), ("changed",)),
                       build=lambda k, v, n, loose: [{k or "": v, "n": n, "changed": "2026-03-14"}, list(loose)],
                       extra=[[{"body": "x", "n": {"0": "a"}, "changed": "2026-03-14"}, ["changed"]],
                              [{"0": {"0": "b"}, "n": ["y", 2], "changed": "2026-03-14"}, []]]),
    "backup._manifest_digest": _to("backup._manifest_digest", MANIFEST),
    "settings.rules_print": _to("settings.rules_print", name("run"), value(base=True), name("Running"), value(base=10),
                                build=lambda match, rx, label, minutes: [[{"match": match, "regex": rx, "name": label,
                                                                           "minutes": minutes}]],
                                extra=[[[{"match": "a", "regex": {"0": 1}, "name": "b", "minutes": ["x", 2]}]],
                                       [[{"match": "a", "regex": ["y", 3], "name": "b", "minutes": {"0": 4}}]]]),
    "config.cookie_suffix": _to("config.cookie_suffix", name("/sanguity")),
    "config.fingerprint": _to("config.fingerprint", name("made-up-value")),
    "offsite_jobs.target_id": (lambda cfg: S.offsite_jobs.target_id(types.SimpleNamespace(**cfg)),
                               Args(chosen("s3", "webdav"), name("https://example.org"), name("bucket"), name("backups/"),
                                    build=lambda k, e, b, p: [{"kind": k, "endpoint": e, "bucket": b, "prefix": p}])),
    "offsite_jobs._tested_key": (lambda v, sign_in: S.offsite_jobs._tested_key(v, sign_in),
                                 Args(chosen("password", "access"), name("https://example.org"), name("made-up-secret"),
                                      build=lambda how, endpoint, secret: [
                                          {"kind": "s3", "endpoint": endpoint, "bucket": "b", "prefix": "p/", "region": "r",
                                           "addressing": "path", "user": "u"},
                                          {"password": secret} if how == "password" else {"access_key_id": "AK", "secret": secret}])),
    "notify._env_origin": (_env_hash, Args(name("tk_madeup0123456789"))),
    "cycle.LEFT_OUT": (lambda: S.cycle.LEFT_OUT, Args(build=lambda: [])),
    # a start's own: what tells whether the milestones are still as it gave them
    "milestones._as_given": (_milestones, _part(_texts(lambda label, day: [[{"label": label, "date": day}]],
                                                 name("Surgery"), date("2026-03-14")), 8)),
    # the phone app's: what it keeps, what it is told and what it sends back
    "main._phones_profiles": (_phones_profiles, _part(_texts(
        lambda first, uid, second: [[[1, first, uid], [2, second, None]]],
        name("Alex"), name("0123456789abcdef"), name("Sam")), 8)),
    "phone_backup._held": (_held, _part(_texts(
        lambda who, title, amount, pid: [[[1, who]], [[pid, title, amount]]],
        name("Alex"), name("Office visit"), chosen(12.5, 12, None, "12.50"), chosen(1, 2, None),
        # what repr escapes; a row that's no profile's, and one of a table that isn't counted
        more=[[[[1, "a\\b"]], [[1, "it's", 1]]],
              [[[1, "both ' and \""]], [[1, "plain", 1]]],
              [[[1, "Alex"]], [], [[2, _long(4)]], [[1, _long(5)]]]]), 8)),
    "phone_meds.ref": _to("phone_meds.ref", name("lisinopril")),
    "phone_meds._id": (lambda day, slot, said, key, end: S.phone_meds._id(day, slot, said, {"key": key}, end), _part(_texts(
        lambda *v: list(v), date("2026-03-14"), name("T08:00.1"), name("Examplol, 5 mg at 8:00 AM"),
        name("lisinopril"), chosen("", ".y", ".p")), 20)),
    # the settings' rows as the table holds them: the value or the sealed text, never both
    "phone_move.stamp": (_stamp, _part(_texts(
        lambda key, value, sealed, changed, bare, others, pid: [
            bare, others, [[1, key, value, None, pid, changed], [2, "units", None, sealed, None, changed]]],
        P(NAMES, "overview.keyLabs", [t for t in TEXTS if t is not None]), _held_text('{"lab": "si"}', 1),
        _held_text("enc:made-up", 2), chosen(1773480600, 0, 1773480601), chosen(False, True), chosen(False, True),
        chosen(None, 1)), 8)),
    "phone_reminders.coming": (_coming, _part(Args(
        number(), chosen(1800000000, 1800000000.0, 1800000000.5, 0), chosen(None, 1800000000.0, 1800086400)))),
    "phone_review._mark": (_recording("phone_review._mark"), _part(_texts(
        lambda ident, said, why, option, words, many: [{"id": ident, "said": said, "why": why, "many": many, "options": [
            {"value": option, "said": words, "own": True}, {"value": "own", "said": "Keep it as a test of its own", "own": False}]}],
        name("lab:0123456789abcdef"), name("Which one is it?"), name("Why"), name("0f1e2d3c4b5a6978"), name("Glucose"),
        chosen(False, True)), 20)),
    "phone_review._marked": (lambda jid, out: S.phone_review._marked(jid, out)["mark"], _part(_texts(
        lambda state, title, jid, can: [jid, {"title": title, "state": state, "can_add": can}],
        name("preview"), name("Your files"), number(), chosen(False, True)), 8)),
    "phone_review._values": (_recording("phone_review._values"), _part(Args(
        few(name("Glucose"), 2), few(name("Sugar"), 2), extra=[
            [[_long(0), _long(1)], [_long(2), _long(3), _long(2)]],
            # a unit question's: what each option does, and to what (phone_review._unit_asks)
            [[_long(7), _long(4), _long(8)], [[{"choice": "other", "target": _long(5)}, _long(6)],
                                             [{"choice": "together"}, [_long(9), _long(10), None]]]]]), 20)),
    "phone_taking._print": (_recording("phone_taking._print"), _part(_texts(
        lambda stop, reason, status, again: [{"stop": stop, "reason": reason, "status": status, "again": again}],
        name("2026-03-14"), name("Side effects"), name("stopped"), name(None),
        more=[[{"stop": "a", "note": "not part of it"}]]), 20)),
    "phone_type._hash": (lambda of: S.phone_type._hash(*of), _part(_texts(
        lambda a, b, c: [[a, b, c]], name("Glucose"), name("5.4"), name("mg/dL"),
        more=[[["a", [_long(3), 1], 2.5]],
              # the mark of a form's answer (phone_type._answer): what it says, then what would be saved
              [[{"problems": [{"row": 1, "field": _long(4), "said": _long(5)}], "said": [_long(6)], "flags": [],
                 "asks": [{"id": _long(7), "said": _long(8)}], "already": None, "button": _long(9), "can_save": True},
                [[{"date": "2026-03-14", "time": "", "test": _long(10), "value": "5.4", "unit": "mg/dL"}],
                 [{"kind": "visit", "date": "2026-03-14", "title": _long(11)}]]]]]), 8)),
    "phone_words._copied": (lambda h: _file(h, _copied), Args(P(
        None, b"made up".hex(), [t.encode("utf-8", "surrogatepass").hex() for t in [*TEXTS, _long(0)] if t is not None],
        lambda rng: rng.randbytes(rng.randint(0, 100)).hex()))),
    "series._key": (_recording("series._key"), _part(_texts(
        lambda *v: list(v), name(), name("2345-7"), unit(), name("csv_labs"),
        more=[["Glucose", None, "mg/dL", "csv_labs"]]), 8)),
}

# the entries whose arguments are a field's value of any type, not only text
ANY_VALUE = {n for n, (_, a) in TABLE.items() if any(p.fixed is VALUES for p in a.parts)}

# Every place in server/ and watch/ that hashes, and the entry that runs it (tests/test_recorder_keys.py checks each).
REACHED = {
    "server/backup.py:_manifest_digest": "backup._manifest_digest",
    "server/calendar.py:_uid": "calendar._uid",
    "server/calendar.py:_uid_secret": "calendar._uid",
    "server/config.py:cookie_suffix": "config.cookie_suffix",
    "server/config.py:fingerprint": "config.fingerprint",
    "server/crossmatch.py:pair_hash": "crossmatch.pair_hash",
    "server/crypto.py:keyed_name": "crypto.keyed_name",
    "server/csvmap.py:lookup": "csvmap.lookup",
    "server/cycle.py:<module>": "cycle.LEFT_OUT",
    "server/doc_sha.py:secret": "doc_sha.of_bytes",
    "server/doc_sha.py:of_bytes": "doc_sha.of_bytes",
    "server/doc_sha.py:of_file": "doc_sha.of_file",
    "server/doccat.py:key_hash": "doccat.key_hash",
    "server/doccat.py:rec_hash": "doccat.rec_hash",
    "server/ecg.py:key": "ecg.key",
    "server/edits.py:_h": "edits.content_key",
    "server/edits.py:target_hash": "edits.target_hash",
    "server/emergency.py:_key": "emergency._key",
    "server/family.py:entry_key": "family.entry_key",
    "server/fhir_export.py:Bundle.rid": "fhir_export.Bundle.rid",
    "server/fhir_export.py:Bundle.party": "fhir_export.Bundle.party",
    "server/importers/_claims.py:hkey": "_claims.hkey",
    "server/importers/apple_health.py:workout_key": "apple_health.workout_key",
    "server/importers/carespace.py:hkey": "carespace.hkey",
    "server/importers/ccda.py:_hkey": "ccda._hkey",
    "server/importers/csv_labs.py:_key": "csv_labs._key",
    "server/importers/epic_mychart.py:_hkey": "epic_mychart._hkey",
    "server/importers/epic_mychart.py:_letters": "epic_mychart._letters",
    "server/importers/fhir.py:hkey": "fhir.hkey",
    "server/importers/payments_ofx.py:lookup": "payments_ofx.lookup",
    "server/importers/pdf_labs.py:_sha16": "pdf_labs._sha16",
    "server/importers/pdf_labs.py:_hkey": "pdf_labs._hkey",
    "server/jobs.py:_account_key": "jobs._account_key",
    "server/labmap.py:lookup": "labmap.lookup",
    "server/lookmarks.py:ref": "lookmarks.ref",
    "server/manual_items.py:_hkey": "manual_items._hkey",
    "server/notify.py:_refill_tag": "notify._refill_tag",
    "server/offsite_jobs.py:target_id": "offsite_jobs.target_id",
    "server/offsite_jobs.py:_tested_key": "offsite_jobs._tested_key",
    "server/oop.py:_h": "oop._h",
    "server/oop.py:target_hash": "oop.target_hash",
    "server/records.py:_key_secret": "records._hash",
    "server/records.py:_hash": "records._hash",
    "server/records.py:key_hashes": "records.key_hashes",
    "server/rowprint.py:of": "rowprint.of",
    "server/security.py:pepper_mac": "labmap.lookup",
    "server/settings.py:rules_print": "settings.rules_print",
    "server/unitchoices.py:lookup": "unitchoices.lookup",
    "server/edits.py:content_key": "edits.content_key",
    "server/edits.py:day_key": "edits.day_key",
    "server/importers/_payments.py:Keys.__call__": "_payments.Keys",
    "server/importers/ccda.py:_Out.unique": "ccda._Out.unique",
    "server/importers/epic_mychart.py:_Out.unique": "epic_mychart._Out.unique",
    "server/importers/fhir.py:resource_key": "fhir.resource_key",
    "server/lookmarks.py:target": "lookmarks.target",
    "server/oop.py:payment_key": "oop.payment_key",
    "watch/receiver.py:Store._hae_workout": "receiver.Store._hae_workout",
    "server/manual_items.py:_claim": "manual_items.read",
    "server/manual_items.py:_document": "manual_items.read",
    "server/manual_items.py:_immunization": "manual_items.read",
    "server/manual_items.py:_med": "manual_items.read",
    "server/manual_items.py:_payment": "manual_items.read",
    "server/manual_items.py:_problem": "manual_items.read",
    "server/manual_items.py:_rx": "manual_items.read",
    "server/manual_items.py:_stay": "manual_items.read",
    "server/manual_items.py:_study": "manual_items.read",
    "server/manual_items.py:_upcoming": "manual_items.read",
    "server/manual_items.py:_visit": "manual_items.read",
    "server/manual_items.py:_workout": "manual_items.read",
    "server/edits.py:add_batch": "edits.add_batch",
    "server/notify.py:_env_origin": "notify._env_origin",
    "server/uploads.py:_key": "uploads._key",
    "watch/receiver.py:hae_dose": "receiver.hae_dose",
    "server/stale.py:rev": "stale.rev",
    "server/main.py:_phones_profiles": "main._phones_profiles",
    "server/milestones.py:_as_given": "milestones._as_given",
    "server/phone_backup.py:_held": "phone_backup._held",
    "server/phone_meds.py:ref": "phone_meds.ref",
    "server/phone_meds.py:_id": "phone_meds._id",
    "server/phone_move.py:stamp": "phone_move.stamp",
    "server/phone_reminders.py:coming": "phone_reminders.coming",
    "server/phone_reminders.py:coming.tag": "phone_reminders.coming",
    "server/phone_review.py:_mark": "phone_review._mark",
    "server/phone_review.py:_marked": "phone_review._marked",
    "server/phone_review.py:_values": "phone_review._values",
    "server/phone_taking.py:_print": "phone_taking._print",
    "server/phone_type.py:_hash": "phone_type._hash",
    "server/phone_words.py:_copied": "phone_words._copied",
    "server/series.py:_key.said": "series._key",
}


def _why(reason, *places):
    return dict.fromkeys(places, reason)


NOT_COMPARED = {
    **_why("puts together what phone_type._hash or phone_review._values hashes (each in TABLE): which fields, and how they "
           "are written, nothing compares, as no layer runs phone mode",
           "server/phone_review.py:_name_asks", "server/phone_review.py:_payment_asks", "server/phone_review.py:_unit_asks",
           "server/phone_type.py:_Results._own", "server/phone_type.py:_already_ask", "server/phone_type.py:_answer",
           "server/phone_type.py:_chart_ask", "server/phone_type.py:_lab_ask", "server/phone_type.py:_no_unit_ask",
           "server/phone_type.py:_unit_asks"),
    **_why("an Undo's signature: it lives between two requests, and each server checks only its own",
           "server/doccat.py:_undo_mac", "server/doccat.py:_change_mac", "server/docrules.py:_sign"),
    **_why("a row's version, or a question's name, between two requests: nothing stored is found by it",
           "server/journal.py:version", "server/ecard.py:version", "server/routes_manual.py:_unit_key",
           "server/once.py:_key"),
    **_why("a sign-in's secret, token or one-time code, not a record's key: its format is checked with the other sealed "
           "formats and tokens",
           "server/security.py:_peppered", "server/twofactor.py:_code",
           "server/twofactor.py:recovery_hash", "server/twofactor.py:recovery_matches", "server/oidc.py:_hash",
           "server/connections.py:_hash", "server/smart.py:pkce", "server/smart.py:new_key"),
    **_why("the key file's id in a sealed file's header: a sealed format, not a record's key", "server/crypto.py:_key_id"),
    **_why("the SHA-256 of a whole file or object, checked against the same bytes: a backup or an off-site copy",
           "server/backup.py:_put_server_files", "server/backup.py:create.add", "server/backup.py:_Hashed.__init__",
           "server/backup.py:verify", "server/backup.py:check", "server/offsite.py:seal_file",
           "server/offsite.py:sha256_of", "server/offsite_s3.py:_digests", "server/offsite_s3.py:_File.pieces",
           "server/offsite_s3.py:Target.put", "server/offsite_s3.py:Target._parts", "server/offsite_webdav.py:_File.pieces",
           "server/offsite_webdav.py:Target.put", "server/phone_backup.py:_opens_to"),
    **_why("tells which files of one upload hold the same bytes, within one call: the digest is not kept or sent",
           "server/phone_keep.py:_files"),
    **_why("what a storage service's own protocol asks to be signed or named",
           "server/offsite_s3.py:_hmac", "server/offsite_s3.py:sign", "server/offsite_webdav.py:Target.__init__"),
    **_why("made with a salt of the running process, and never stored", "server/demo_limits.py:Limits.key"),
    **_why("connected sources are hidden and not carried over", "server/sync.py:_ref"),
    **_why("an upload's digest, plain SHA-256 of the file's bytes as archived: stored for good in the receiver's `processed` "
           "table (and part of the archived file's name), so a second writer must make it the same; a plain hash of bytes, "
           "with no rule of its own to record",
           "watch/receiver.py:Store.catch_up", "watch/receiver.py:Store.cycle_purge", "watch/receiver.py:_archive",
           "watch/receiver.py:H._keep"),
    **_why("checks the sender's signature of an upload's bytes (HMAC-SHA256 under the sender's secret); nothing is stored",
           "watch/receiver.py:H.do_POST"),
    **_why("the bundle's own id, of the profile and the time, made inside the export: the fhir layer of a case holds it",
           "server/fhir_export.py:stream"),
    **_why("gives its file's bytes to _sha16, which is in TABLE", "server/importers/pdf_labs.py:parse"),
    **_why("an importer puts the fields together here and hands them to a function of TABLE that hashes them: which fields, "
           "and how they are written, only an upload case that reaches this line compares",
           "server/importers/apple_health.py:_Aggregates.workout", "server/importers/carespace.py:parse",
           "server/importers/ccda.py:_allergies", "server/importers/ccda.py:_family",
           "server/importers/ccda.py:_immunizations", "server/importers/ccda.py:_meds",
           "server/importers/ccda.py:_problems", "server/importers/ccda.py:_results", "server/importers/ccda.py:_visit",
           "server/importers/claims_bcbs.py:parse", "server/importers/claims_csv.py:_add",
           "server/importers/claims_uhc.py:parse", "server/importers/epic_mychart.py:_export",
           "server/importers/epic_mychart.py:_messages", "server/importers/epic_mychart.py:_results",
           "server/importers/payments_csv.py:parse", "server/importers/payments_firefly.py:_read",
           "server/importers/payments_ofx.py:_read", "server/importers/payments_qif.py:_read",
           "server/importers/pdf_labs.py:_build"),
    **_why("names an item of Waiting for you between two reads, by lookmarks.ref (in TABLE); what is stored of an answer "
           "is lookmarks.target (in TABLE)",
           "server/look.py:<module>", "server/look.py:dates", "server/look.py:fix_date", "server/look.py:points",
           "server/look.py:same_claims", "server/look.py:same_visits", "server/look.py:say"),
    **_why("finds or files an answer by lookmarks.target (in TABLE), of keys made elsewhere",
           "server/look.py:part_payments", "server/lookmarks.py:move_keys", "server/lookmarks.py:restore",
           "server/lookmarks.py:write", "server/oop.py:annotate.refused"),
    **_why("a calendar event's uid: what names the event is put together here and hashed by calendar._uid (in TABLE); "
           "which names, only the reminders layer of a case compares",
           "server/calendar.py:build", "server/calendar.py:build.event"),
    # callers of records._hash, records.key_hashes, doccat.key_hash and rec_hash, doc_sha and crypto.keyed_name (each in TABLE)
    **_why("finds or files a record or a file by a hash an entry of TABLE makes, of a key or bytes made elsewhere",
           "server/doc_add.py:_already_linked", "server/doc_add.py:_drop_catalogue", "server/doc_add.py:_written",
           "server/doc_add.py:add", "server/doc_sha.py:step", "server/doccat.py:_hashes", "server/doccat.py:bulk",
           "server/doccat.py:drop_links", "server/doccat.py:link", "server/doccat.py:link_or_show",
           "server/doccat.py:link_state", "server/doccat.py:links_to", "server/doccat.py:move_keys", "server/doccat.py:put",
           "server/doccat.py:relink", "server/doccat.py:restore_links", "server/doccat.py:row", "server/doccat.py:unlink",
           "server/docrules.py:apply", "server/docrules.py:matching", "server/edits.py:loses_file",
           "server/export.py:_kept_names", "server/history.py:_documents_named", "server/history.py:_still_named",
           "server/phone_keep.py:keep", "server/phone_undo.py:_Plan._links", "server/phone_undo.py:in_use",
           "server/phone_undo.py:still_named.find", "server/records.py:backfill_key_hashes.hashed",
           "server/preview.py:_changed", "server/preview.py:_own_keys", "server/preview.py:find",
           "server/preview.py:held_by", "server/preview.py:withdrawn", "server/records.py:backfill_key_hashes", "server/records.py:events_with_keys",
           "server/records.py:rekey_stamped", "server/records.py:store", "server/routes_doccat.py:_made",
           "server/routes_doccat.py:details", "server/routes_doccat.py:link_doc", "server/sync.py:_events_with_key",
           "server/sync.py:_give_keys", "server/sync.py:_lab_days_listing", "server/sync.py:_link_labdays",
           "server/sync.py:_save", "server/sync.py:fetch_anyway"),
}

# places whose function a layer of the recording calls, and not an entry of TABLE: the layer (layers/<name>.py)
IN_A_LAYER = {"server/security.py:token_hash": "tokens"}

# ---------------------------------------------------------------- running

def call(name_, args):
    """What TABLE[name_] gives for args, or what it refused them with."""
    try:
        return TABLE[name_][0](*copy.deepcopy(args))
    except Exception as e:
        return canon.Refused(type(e).__name__, str(e))


def rows(name_, count, seed):
    """[[arguments, result]] of one entry. Each entry's seeded inputs are its own: adding one changes no other."""
    return [[args, call(name_, args)] for args in TABLE[name_][1].rows(count, random.Random(f"{seed}:{name_}"))]


def _commit(code):
    """{"commit"} of a checkout whose server/ is as committed, or else {"digest"} of server/'s files."""
    def git(*args):
        return subprocess.run(["git", "-C", code, *args], capture_output=True, text=True, check=True).stdout.strip()
    try:
        if os.path.exists(os.path.join(code, ".git")) and not git("status", "--porcelain", "--", "server"):
            return {"commit": git("rev-parse", "HEAD")}
    except (OSError, subprocess.CalledProcessError):
        pass
    digest = hashlib.sha256()
    for folder, folders, names in os.walk(os.path.join(code, "server")):
        folders[:] = sorted(x for x in folders if x != "__pycache__")
        for leaf in sorted(names):
            path = os.path.join(folder, leaf)
            with open(path, "rb") as f:
                digest.update(os.path.relpath(path, code).encode() + b"\0" + hashlib.sha256(f.read()).digest())
    return {"digest": "sha256:" + digest.hexdigest()}


def _write(path, value):
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(canon.dumps(value))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--code", required=True, help="the checkout the server is imported from")
    p.add_argument("--out", required=True, help="the recording's folder; keys/ is written in it")
    p.add_argument("--count", type=int, default=COUNT, help="seeded inputs per function, after the fixed ones")
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args(argv)
    setup(a.code)
    out = os.path.join(a.out, "keys")
    os.makedirs(out, exist_ok=True)
    made = {"format": canon.FORMAT, "code": _commit(a.code), "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version, "unicode": unicodedata.unidata_version, "pypdf": metadata.version("pypdf"),
            "cases": {"keys": list(TABLE)}}
    _write(os.path.join(a.out, "made.json"), made)
    for name_ in TABLE:
        _write(os.path.join(out, f"{name_}.json"), rows(name_, a.count, a.seed))
    _write(os.path.join(a.out, "made.json"), {**made, "done": True})


if __name__ == "__main__":
    main()
