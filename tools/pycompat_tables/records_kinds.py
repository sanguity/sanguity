"""records_kinds: what 0.4.2's own kinds.py, encounters.py and records.py make of made-up records. A line is a name, its
arguments as a JSON list, then JSON; the server's modules are the checkout's.

  record  a number; a record of tests/odd_records.py by its part of a record
  value   a number; a value put at places of the records
  read    [number, place, values by number]; for each put at the place of that record (a number of none: the record as
          it is), what kinds.read gives as a server and as the phone, [hash, values left out] each, the phone's null where
          it is the same
  meta    an import's profile-wide lists as records.meta_of reads them: [the lists, values left out]
  shown   [event, detail] after kinds.shown
  tidy    [events, details]; [how many changed, events, details] after encounters.tidy
  merge   [lists of each import]; them put together as records._assemble does"""
import copy, hashlib, json, random, sys

from pycompat_tables._labs import ROOT, line

CRATE = "records"
UNICODE = "15.0.0"

VALUES = [None, 1.5, 5, 0, {"a": 1}, "x", [1], True, False, [{"a": 1}], "", "  ", " 5 ", "1_000", "nan", "1e400", "-0",
          float("inf"), 10 ** 30, [], {}, ["a", "b"], [None], [None, "a"], [1, 1.0, True, "1"], ["a", "a"], "2026",
          "2026-03", "2026-13", "2026-03-02", "2026-02-30", "2026-03-02T24:00", "2026-03-02x and more",
          "2026-03-02 09:00 junk", "2026-03-02T09:00:00.5+05:30", "\u0662\u0660\u0662\u0666", ["x", 5],
          [["2026", 5, "1", None, 5, 6, 7, 8, 9]], [["x", 1]], [[None, "a", None]], [5], {"type": "labday"},
          "\U0001f600 \u00e9\n\"\\", "\u00e9" * 4100, ["a" * 3000, "b" * 3000]]


def server():
    """(kinds, encounters, records, odd_records)"""
    for folder in (ROOT, ROOT + "/tests"):
        if folder not in sys.path:
            sys.path.insert(0, folder)
    import odd_records
    from server import encounters, kinds, records
    return kinds, encounters, records, odd_records


def dumps(v):
    return json.dumps(v, separators=(",", ":"), sort_keys=False)


def records_of(data):
    """(part, record) of each kind of record odd_records gives, and of the rows inside them"""
    for e in data["events"][:4]:
        yield "event", e
    for d in data["details"].values():
        yield "detail", d
    yield "series", data["labs"][0]
    yield "cost", data["costs"][0]
    yield "watch", data["watch"]
    yield "meta", {k: v for k, v in data.items() if k not in ("events", "details", "labs", "costs", "watch", "imports")}
    yield "point", data["labs"][0]["pts"][0]
    yield "text point", data["labs"][0]["txt"][0]


def places(v, at=()):
    yield at
    if isinstance(v, dict):
        for k, x in v.items():
            yield from places(x, (*at, k))
    elif isinstance(v, list):
        for i, x in enumerate(v[:1] if v and isinstance(v[0], dict) else v):
            yield from places(x, (*at, i))


def put(record, at, value):
    if not at:
        return copy.deepcopy(value)
    out = copy.deepcopy(record)
    inner = out
    for step in at[:-1]:
        inner = inner[step]
    inner[at[-1]] = copy.deepcopy(value)
    return out


def said(kinds, part, value, phone):
    from server import config
    was, config.PHONE = config.PHONE, phone
    try:
        left = []
        got = kinds.read(part, copy.deepcopy(value), left)
        return [hashlib.sha256(dumps(got).encode()).hexdigest()[:12], len(left)]
    finally:
        config.PHONE = was


OWN = [
    ("event", {"id": 1, "k": "lab", "_keys": ["a"], "folded": [1], "keyDoc": 1, "__": 2, "t": "2026"}),
    ("detail", {"type": "result", "same": 1, "_x": 2, "rows": [5, ["a"], None, "x", ["b", 1]], "keys": ["1", "2", "3", "4", "5"],
                "rowsFrom": [[1, "t"]] * 5}),
    ("detail", {"type": "result", "rows": [["a"], []], "keys": ["1"]}),
    ("detail", {"rows": [{}], "keys": "x", "rowsFrom": [1]}),
    ("detail", {"type": "labday", "ids": [1, 1, "1", True, 2.0, 2]}),
    ("detail", {"type": "conversation"}), ("detail", {"type": "letter", "html": None}), ("detail", {"type": ["x"]}),
    ("meta", {"_x": 1, "familyHistory": ["x", {"conditions": "Made up"}, {"conditions": "  "}], "other": {"_y": 1}}),
    ("meta", {"problems": [{"reactions": "Hives"}, {"reactions": " "}, {"reactions": 5}]}),
    ("series", {"records": [None, "a", 5]}),
]

WORDS = ["Chart", "Review", "Results", "Check", "Telephone", "Phone", "Call", "to", "patient", "Refill", "Orders", "Only",
         "Lab", "Fax", "Care", "Management", "PCM", "RN", "History", "Referral", "Request", "Office", "Visit", "Message",
         "E-mail", "Letter", "(in)", "Outside", "Records", "Prior", "Auth", "Nurse", "Scanning", "Documentation", "with",
         "Doctor", "-", ":", "follow up"]
BILLED = ["PR ", "99213 ", "", "OFFICE/OUTPATIENT ", "ESTABLISHED ", "NEW ", "PATIENT ", "E/M ", "MDM ", "40 MIN", "MINUTES ",
          "SYNCHRONOUS AUDIO-VIDEO ", "AUDIO ONLY ", "TELEPHONE ", "ONLINE DIGITAL ", "EMERGENCY DEPT ", "HOSPITAL CARE ",
          "INITIAL HOSPITAL ", "SUBSQ ", "CONSULT ", "PREVENTIVE ", "WELL CHILD ", "NURSE VISIT ", "99211 ", "LEVEL 3 ",
          "VST ", "OFFICE VISIT ", "O/P ", "OFFICE ", "EST ", "(25)", ", ", "  "]
REMINDERS = ["Appointment Reminder", "Upcoming appointment scheduled", "Reminder: your appointment", "reminder about an appointment",
             "Appointment Cancelled", "Appointment rescheduling", "Appointment Request", "A message", "Appointment", "Reminder"]
DATES = ["", " for 3/2/26", " on 03/02/2026", " for 3/3/26", " on 3/2/2026 ", "for 3/2/26", "  for 13/40/26",
         " for \u0663/\u0662/\u0662\u0666"]
KINDS = ["visit", "visit", "visit", "appt_msg", "auto_msg", "message", "contact", "lab"]


def titled(chance):
    way = chance.randrange(5)
    if way == 0:
        title = " ".join(chance.choice(WORDS) for _ in range(chance.randrange(1, 5)))
        title = chance.choice([title, title.upper(), title.lower(), "  " + title + " "])
    elif way < 3:
        title = "".join(chance.choice(BILLED) for _ in range(chance.randrange(1, 7)))
        title = chance.choice([title, title, title.capitalize(), title + "x"])
    elif way == 3:
        title = chance.choice(REMINDERS) + chance.choice(DATES)
    else:
        title = chance.choice(["PR OFFICE VISIT", "Chart Review", "Appointment reminder", " " * 301, "x" * 299])
        title = title + " " * chance.choice([0, 300 - len(title), 301])
    return title


def tidied(encounters):
    chance = random.Random("records_kinds tidy")
    for batch in range(60):
        events, details = [], {}
        for n in range(1, 31):
            e = {"id": n, "t": chance.choice(["2026-03-02T09:00:00", "2026-03-03", "", None]), "k": chance.choice(KINDS),
                 "title": titled(chance)}
            if chance.random() < 0.1:
                e["key"] = chance.choice(["manual:1", "test:1", None, 5])
            if chance.random() < 0.05:
                e["title"] = None
            events.append(e)
            if chance.random() < 0.7:
                details[str(n)] = chance.choice([{"type": "visit"}, {"type": "visit", "note": "Made up"},
                                                 {"billed": "as it was", "note": ""}, [1]])
        before = dumps([events, details])
        events, details = json.loads(before)
        yield before, [encounters.tidy(events, details), events, details]


def lines():
    kinds, encounters, records, odd_records = server()
    chance = random.Random("records_kinds")
    out = []
    # through JSON: odd_records shares lists between records, which a place put into would change together
    every = [(part, json.loads(json.dumps(record))) for part, record in [*records_of(odd_records.whole()), *OWN]]
    values = VALUES + list(odd_records.ODD.values())
    out += [line("value", [n], v) for n, v in enumerate(values)]
    for n, (part, record) in enumerate(every):
        out.append(line("record", [n], [part, record]))
        for at in places(record):
            picked = sorted(chance.sample(range(len(VALUES)), 12)) + list(range(len(VALUES), len(values)))
            server_says = [said(kinds, part, put(record, at, values[i]), False) for i in picked]
            phone = [said(kinds, part, put(record, at, values[i]), True) for i in picked]
            out.append(line("read", [n, list(at), picked], [server_says, None if phone == server_says else phone]))
        server_says, phone = [said(kinds, part, record, False)], [said(kinds, part, record, True)]
        out.append(line("read", [n, [], [None]], [server_says, None if phone == server_says else phone]))

    from server import crypto
    real, records._dec = records._dec, lambda v: copy.deepcopy(v)
    try:
        for meta in ({"costs": [[1, {"ins": "x"}], [2, 5], ["1", {}], [True, {"d": 5}], [1], 5], "source": 5},
                     {"costs": 5}, {"costs": []}, [1], None, {"source": "x", "_a": 1}):
            left = []
            got = records.meta_of(meta, left)
            out.append(line("meta", [meta], [got, len(left)]))
    finally:
        records._dec = real

    for k in ("lab", "labitem", "visit", "note", "", "contact"):
        for detail in (None, {}, {"ids": None}, {"ids": [1]}, [1]):
            if k == "lab" and isinstance(detail, list):
                continue
            e, d = {"k": k}, copy.deepcopy(detail)
            kinds.shown(e, d)
            out.append(line("shown", [{"k": k}, detail], [e, d]))

    for before, after in tidied(encounters):
        out.append("\t".join(("tidy", before, dumps(after))))

    for _ in range(300):
        metas = []
        for _ in range(chance.randrange(1, 4)):
            meta = {}
            for key in chance.sample(["problems", "source", "outOfPocket", "built", "upcoming"], chance.randrange(5)):
                entry = {"name": chance.choice("abc"), "ver": {"at": "x"}}
                meta[key] = chance.choice([[entry], [entry, 5], "x", 5, None, {"payments": [entry], "as": {"of": [1]}},
                                           {"ver": 1, "payments": 5}, {}])
            metas.append(meta)
        into = {}
        for meta in metas:
            records._merge(into, records._unversioned(copy.deepcopy(meta)))
        out.append(line("merge", [metas], into))
    return out
