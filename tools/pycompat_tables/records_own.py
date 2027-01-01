"""records_own: what 0.4.2's problems.py, family.py, journal.py, followups.py and rec_requests.py make of made-up rows. A
line is a name, its arguments as a JSON list, then JSON.

  problems  [problem rows]; [marked, conditions, allergies, none_known, has_allergy, none_code of each,
            listed_though_none_known of each]
  words     [words]; [plain, grave, high, graded, unranked]
  family    [records' entries, own rows]; [with_entries' shown, hidden, summary_rows of the shown]
  journal   [journal rows, photo rows, spot rows]; listing
  followups [rows]; listing
  requests  [rows, imports as [id, at, events]]; [listing, listing as kept]"""
import contextlib, json, os, random, sqlite3, sys

CRATE = "records"
UNICODE = "15.0.0"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto, family, followups, journal, problems, rec_requests, stale
    return crypto, family, followups, journal, problems, rec_requests, stale


@contextlib.contextmanager
def opened():
    """The server's sealed columns read as they are, and a row's version as its number"""
    crypto, *_, stale = server()
    was = crypto.dec, stale.rev
    crypto.dec, stale.rev = (lambda text: text), (lambda row, more=(): f"r{row['id']}")
    try:
        yield
    finally:
        crypto.dec, stale.rev = was


def line(name, args, said):
    return "\t".join((name, json.dumps(args, separators=(",", ":")), json.dumps(said, separators=(",", ":"))))


# ---------------------------------------------------------------- the problem list

NAMES = ["Penicillin", "penicillin ", "PENICILLIN", "Latex", "Peanut", "Straße", "STRASSE", "Ångström dust", "İodine",
         "Essential hypertension", "essential  Hypertension", "Asthma", "Allergy to penicillin", "Migraine", "Σίσυφος"]
NONE = ["No known allergies", "NKDA", "N.K.D.A.", "NKA", "No known drug allergies", "No known food allergies", "NKFA",
        "No Known Drug Allergies (situation)", "No allergies", "Drug allergies: NKDA", "Drug allergies: NKFA",
        "No known drug allergies except penicillin", "Allergies", "None", "No known food or drug allergies",
        "no known environmental allergies", "None known", "No known latex allergy", "NKDA (confirmed)"]
STATUSES = ["", "", "Active", "active", "Resolved", "resolved", "Inactive", "Refuted", "refuted", "Entered in error",
            "entered-in-error", "entered  in-error", "Recurrence", "relapse", "Remission", "Completed", "unconfirmed", "İnactive"]
SEVERITIES = ["", "", "Mild", "Moderate", "Severe", "severe (severity modifier)", "Severe severity", "moderate to severe",
              "Life threatening severity", "Life-threatening", "Fatal", "not severe", "non-severe", "High", "Medium", "Minor",
              "Unknown", "unable to assess", "CRITH", "CRITL", "CRITU", "High criticality", "Low", "ſevere", "Bad",
              "Severe reaction (finding)", "None", "n/a", "NA", "severity", "lethal"]
DATES = ["", None, "2010-01-01", "2026-03-02", "2026-03-02T09:00:00", "2025", "2025-07"]
SOURCES = ["", "Maple Grove Clinic", "maple grove clinic", "Northfield Lab", "Hospital B", "  Hospital   B "]
REACTIONS = ["Hives", "hives", "Rash", "Anaphylaxis", "None", "No known reactions", "", "  Rash  "]


def problem(r):
    p = {}
    kind = r.choice(["Allergy", "Allergy", "Allergy", "Diagnosis", "Problem", None])
    if kind:
        p["type"] = kind
    allergy = kind == "Allergy"
    none = allergy and r.random() < .35
    name = r.choice(NONE if none else NAMES[:r.choice([3, 5, len(NAMES)])])
    if r.random() < .93:
        p["name"] = ("Allergy: " if allergy and r.random() < .7 else "") + name
    for key, values in (("status", STATUSES), ("date", DATES), ("src", SOURCES)):
        if r.random() < .7:
            p[key] = r.choice(values)
    if allergy:
        if r.random() < .5:
            p["substance"] = name
        reactions = r.sample(REACTIONS, r.choice([0, 0, 1, 2])) if not none or r.random() < .2 else []
        if reactions:
            p["reactions"] = reactions if r.random() < .9 else reactions[0]
            if r.random() < .4:
                p["name"] = f"{p.get('name', name)} ({', '.join(x.strip() for x in reactions if x.strip())})"
        for key in ("severity", "criticality"):
            if r.random() < (.12 if none else .5):
                p[key] = r.choice(SEVERITIES)
        if r.random() < .15:
            p["code"] = r.choice(["7980", "716186003", "409137002", "429625007", "428607008", "716184000", "x1"])
            p["system"] = r.choice(["RxNorm", "SNOMED CT", "2.16.840.1.113883.6.96", "local", None])
        if r.random() < .15:
            p[r.choice(["note", "note", "comment", "notes", "description", "reaction"])] = r.choice(
                ["Hives with penicillin", "No known allergies", "patient reports no known allergies", "Other",
                 "NKA-NO KNOWN ALLERGIES", "x " * 120, "word " * 40])
    if r.random() < .04:
        p["noneKnown"] = True
        p["noted"] = "given by a file"
    return p


def allergy(name, **more):
    return {"type": "Allergy", "name": f"Allergy: {name}", "substance": name, **more}


HAND = [
    [allergy("Penicillin", severity="Mild", src="A", date="2020-01-01"), allergy("penicillin", severity="Severe", src="B", date="2019-01-01")],
    [allergy("Latex", status="Active", src="A"), allergy("Latex", status="Resolved", src="B", severity="Fatal")],
    [allergy("Latex", status="Resolved", src="A")],
    [allergy("Peanut", severity="Bad", src="A"), allergy("Peanut", severity="Moderate", src="B")],
    [allergy("No known allergies", src="A"), allergy("NKDA", src="B"), allergy("NKFA")],
    [allergy("No known allergies", note="Hives with " + "penicillin " * 30)],
    [{"type": "Diagnosis", "name": "Asthma", "status": "Active", "src": "A", "date": "2020"},
     {"type": "Problem", "name": "asthma", "status": "Resolved", "src": "B", "date": "2019-05-01"},
     {"type": "Problem", "name": "Asthma", "status": "", "src": "a"}],
    [allergy("Latex", severity="Severe", src="A"), allergy("Latex", severity="Life threatening severity", src="B")],
    [allergy("NKFA", code="429625007", system="SNOMED CT", src="A")],
    [allergy("NKFA", code="716186003", system="SNOMED CT", src="A")],
    [allergy("Latex", severity="Severe", src="Old", date="2020-01-01"), allergy("Latex", severity="Severe", src="New", date="2025-01-01")],
    [allergy("NKDA; " * 40, code="409137002", system="SNOMED CT")],
    [allergy("NKDA", reactions={"seen": "Hives"})],
    [{"type": "Allergy", "name": "Allergy: NKDA (None)", "substance": "NKDA", "reactions": ["None"]}],
    [allergy("NKDA", reactions=["Hives"], src="A"), allergy("NKDA", status="Resolved", reactions=["Hives"], src="B"),
     allergy("NKDA", status="Resolved", note="Hives with penicillin", reactions=["Hives"])],
]


def problem_lines(r):
    problems = server()[4]
    cases = HAND + [[problem(r) for _ in range(r.choice([1, 2, 3, 4, 6, 10]))] for _ in range(380)]
    for rows in cases:
        data = {"problems": rows}
        yield line("problems", [rows], [problems.marked(rows), problems.conditions(data), list(problems.allergies(data)),
                                        problems.none_known(data), problems.has_allergy(data), [problems.none_code(p) for p in rows],
                                        [problems.listed_though_none_known(p) for p in rows]])
    for words in SEVERITIES + ["high risk", "Very High (qualifier value)", "Reaction severity: mild", "  Moderate  ", "moderate (disorder) ",
                               "never severe", "seriously", "lifethreatening", "life   threat", "Critical", "crith ", "x" * 500]:
        w = " ".join(words.split())
        yield line("words", [w], [problems.plain(w), problems.grave(w), problems.high(w),
                                  bool(problems._grade(w, problems._SEVERITY) or problems._grade(w, problems._CRITICALITY)),
                                  problems.unranked([["Severe", []]], w)])


# ---------------------------------------------------------------- family history

RELATIONS = ["Mother", "mother", "Father", "Brother", "brother", "Aunt", "maternal grandmother", "Natural mother", "", None]
GIVEN = [None, None, "Ann", "ann ", "Bo", ""]
CONDITIONS = ["Diabetes", "diabetes", "Stroke", "Glaucoma", "Straße", ""]


def condition(r):
    c = {"name": r.choice(CONDITIONS)}
    if r.random() < .4:
        c["onset"] = r.choice(["52", "60", "", " 52 "])
    if r.random() < .2:
        c["death"] = r.choice([True, False])
    return c


def relative_entry(r, i):
    x = {"relation": r.choice(RELATIONS), "conditions": [condition(r) for _ in range(r.choice([0, 1, 1, 2, 3]))]}
    for key, values, often in (("name", GIVEN, .5), ("deceased", [True, False], .4), ("deathAge", ["78", "80", ""], .2),
                               ("src", ["A", "B", "Typed in", ""], .7), ("date", ["2025-01-01", "2026-02-02T10:00", ""], .3),
                               ("key", ["fhir:1", "fhir:2", "ccda:3", "k", " ", f"k{i}"], .7), ("note", ["Made up"], .1),
                               ("ver", [{"of": "2026"}], .1), ("imp", [1], .1), ("own", [{"id": 9}], .03), ("apart", ["old"], .05)):
        if r.random() < often:
            x[key] = r.choice(values)
    return x


def own_row(r, i, entries):
    base = {"id": i, "by": "sam", "at": 1794744000 + i * 90000, "changed": None, "changed_by": None, "rev": f"r{i}"}
    if r.random() < .3 and entries:
        x = r.choice(entries)
        from server import family
        return {**base, "key": family.entry_key(x), "hidden": True, "own": False}
    x = relative_entry(r, i)
    body = {k: x[k] for k in ("relation", "name", "conditions", "deceased", "deathAge", "note") if k in x}
    if r.random() < .3:
        base["changed"] = 1700000000
    return {**base, "key": f"own:{i:08x}", "own": True, **body}


def said_of(i, relation, src, **more):
    return {"relation": relation, "src": src, "key": f"h{i}", "conditions": [], **more}


def named(*names):
    return [{"name": n} for n in names]


def typed(i, **body):
    base = {"id": i, "by": "sam", "at": 1794744000, "changed": None, "changed_by": None, "rev": f"r{i}"}
    return {**base, "key": f"own:{i:08x}", "own": True, **body}


HAND_FAMILY = [
    *(([said_of(1, relation, "A"), said_of(2, relation, "B")], []) for relation in
      ("natural mother", "biological father", "birth mother", "paternal grandfather", "step mother")),
    ([said_of(1, "aunt", "A", conditions=named("Gout", "Stroke")), said_of(2, "aunt", "B", conditions=named("Stroke", "Gout")),
      said_of(3, "aunt", "C", conditions=named("Asthma"))], []),
    ([said_of(1, "uncle", "A", deceased=True), said_of(2, "uncle", "B", deceased=1, conditions=named("Gout"))], []),
    ([said_of(1, "mother", "A", deceased=True, date="2020-01-01"), said_of(2, "mother", "B", deceased=False, date="2025-01-01")], []),
    ([said_of(1, "mother", "A", deceased=True, date="2030-01-01")], [typed(1, relation="mother", deceased=False)]),
    ([said_of(1, "mother", "A", deceased=True, date="2030-01-01")],
     [{**typed(1, relation="mother", deceased=False), "changed": 1999999999}]),
    ([said_of(1, "father", "A", deceased=0)], []),
    ([said_of(1, "sister", "A")], [typed(1, relation="sister", hidden=True)]),
    # of one key, an entry whose conditions are null leaves the one that reads, before or after it
    ([said_of(1, "mother", "A", conditions=named("Gout")), said_of(1, "mother", "A", conditions=None)], []),
    ([said_of(1, "mother", "A", conditions=None), said_of(2, "father", "A"), said_of(1, "mother", "A", conditions=named("Gout"))], []),
]


def family_lines(r):
    family = server()[1]
    for entries, rows in HAND_FAMILY:
        shown, hidden = family.with_entries(entries, rows)
        yield line("family", [entries, rows], [shown, hidden, family.summary_rows({"familyHistory": shown})])
    for n in range(320):
        entries = [relative_entry(r, i) for i in range(r.choice([0, 1, 2, 3, 4, 6, 9]))]
        if n % 9 == 0:
            entries.append("not an entry")
        real = [x for x in entries if isinstance(x, dict)]
        rows = [own_row(r, i + 1, real) for i in range(r.choice([0, 0, 1, 2, 3]))]
        shown, hidden = family.with_entries(entries, rows)
        yield line("family", [entries, rows], [shown, hidden, family.summary_rows({"familyHistory": shown})])


# ---------------------------------------------------------------- the journal, follow-ups and requests

def database():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    kept = "created_by INTEGER, created_name TEXT, created INTEGER, changed_by INTEGER, changed_name TEXT, changed INTEGER"
    db.executescript(f"""CREATE TABLE journal(id INTEGER, profile_id INTEGER, body TEXT, {kept});
        CREATE TABLE followups(id INTEGER, profile_id INTEGER, body TEXT, {kept});
        CREATE TABLE records_requests(id INTEGER, profile_id INTEGER, body TEXT, import_id INTEGER, {kept});
        CREATE TABLE journal_photos(id INTEGER, profile_id INTEGER, entry_id INTEGER, type TEXT, bytes INTEGER, spot_id INTEGER);
        CREATE TABLE journal_spots(id INTEGER, profile_id INTEGER, name TEXT);
        CREATE TABLE imports(id INTEGER, profile_id INTEGER, at INTEGER);
        CREATE TABLE events(id INTEGER, profile_id INTEGER, import_id INTEGER);""")
    return db


def who(r, i):
    """created_by, created_name, created, changed_by, changed_name, changed"""
    by = r.choice([1, 2, None])
    changed = r.random() < .4
    other = r.choice([1, 2]) if changed else None
    return [by, "sam" if by == 1 else "kim", 1794744000 + i, other, f"u{other}" if changed else None, 1794750000 + i if changed else None]


WHO = ("created_by", "created_name", "created", "changed_by", "changed_name", "changed")


def put(db, table, columns, values):
    db.execute(f"INSERT INTO {table}({', '.join(columns)}) VALUES({', '.join('?' * len(values))})", values)


def entry(r):
    kind = r.choice(["note", "symptom", "side_effect", "mood"])
    e = {"kind": kind, "t": r.choice(["2026-11-10", "2026-11-10T09:00", "2026-11-09", "2025-01-01T23:59", None]), "note": r.choice(["", "Made up ✓", "a\nb"])}
    if kind == "mood":
        e.update(mood=r.choice([None, 0, 7]), energy=r.choice([None, 10]))
    else:
        e["title"] = r.choice(["", "Rash", "Céphalée 🙂", None])
        e["severity"] = r.choice([None, 0, 3])
        e["med"] = r.choice([None, "Examplol 5 mg"])
        if r.random() < .3:
            e["where"] = r.choice([["head"], [], ["r-hand", "l-foot"]])
        if r.random() < .3:
            e["group"] = r.choice(["Migraine day", ""])
        if r.random() < .4:
            e["photos"] = [{"id": r.choice([1, 2, 3, 4, 99]), "alt": r.choice(["A red square", ""])} for _ in range(r.choice([0, 1, 2, 3]))]
    return e


def journal_lines(r):
    journal = server()[3]
    # two of one time, the later one given first
    yield from journal_case(journal, [[i, {"kind": "note", "t": "2026-11-10", "note": str(i)}, [1, "sam", 1, None, None, None]]
                                      for i in (2, 1)], [], [])
    for _ in range(90):
        rows = [[i, entry(r), who(r, i)] for i in range(1, r.choice([1, 2, 4, 7]) + 1)]
        spots = [[1, "Left arm"], [2, "Épaule"]][:r.choice([0, 1, 2])]
        photos = [[i, r.choice([1, 2, None]), r.choice(["png", "jpeg"]), 60 + i, r.choice([None, 1, 2])] for i in (1, 2, 3, 4)]
        yield from journal_case(journal, rows, photos, spots)


def journal_case(journal, rows, photos, spots):
    db = database()
    for i, body, w in rows:
        put(db, "journal", ("id", "profile_id", *WHO, "body"), [i, 1, *w, json.dumps(body)])
    for p in photos:
        put(db, "journal_photos", ("id", "entry_id", "type", "bytes", "spot_id", "profile_id"), [*p, 1])
    for s in spots:
        put(db, "journal_spots", ("id", "name", "profile_id"), [*s, 1])
    with opened():
        said = journal.listing(db, 1)
    yield line("journal", [rows, photos, spots], said)


def words_choice(r, b):
    how = r.randrange(5)
    if how == 0:
        b["show_for"] = r.choice([[], [{"id": 1, "name": "sam"}], [{"id": None}, "x", {"id": 2, "name": "kim"}, {"name": "no one"}]])
    elif how == 1:
        b["show"] = r.choice([True, False])
    elif how == 2:
        b.update(show=True, show_by=r.choice([None, 2]), show_name="kim")


def follow_up(r):
    b = {"text": r.choice(["Book the MRI", "Répéter 🙂", ""]), "done": r.choice([True, False])}
    if r.random() < .6:
        b["due"] = r.choice(["2026-12-01", "9999-12-31"])
    if r.random() < .3:
        b.update(said="in 3 months", **{"from": "2026-09-01"})
    if r.random() < .3:
        b["about"] = {"title": "Visit", "id": 4, "t": "2026-01-01"}
    words_choice(r, b)
    return b


def followup_lines(r):
    followups = server()[2]
    for _ in range(90):
        db = database()
        rows = [[i, follow_up(r), who(r, i)] for i in range(1, r.choice([1, 2, 4]) + 1)]
        for i, body, w in rows:
            put(db, "followups", ("id", "profile_id", *WHO, "body"), [i, 1, *w, json.dumps(body)])
        with opened():
            said = followups.listing(db, 1)
        yield line("followups", [rows], said)


def request(r):
    rule = r.choice(["hipaa", "gdpr", "other"])
    b = {"to": r.choice(["Made Clinic", "Clinique Étoile"]), "rule": rule, "status": r.choice(["waiting", "extended", "received", "closed"]),
         "how": r.choice(["", "fax"]), "format": "any", "extended": r.choice([True, False]), "note": "",
         "sent": r.choice(["2026-11-01", "2026-01-31", "2027-11-30", "2024-01-31", "9999-12-15", "9999-10-31", "0001-01-01", "2026-12-31"])}
    if rule == "other":
        b["days"] = r.choice([1, 45, 365])
        b["ext_days"] = r.choice([0, 30, 365])
    words_choice(r, b)
    return b


def request_lines(r):
    requests = server()[5]
    # days that aren't whole, and more than the calendar holds
    hand = [{"to": "A", "rule": "other", "status": "waiting", "sent": "2026-01-10", "extended": False, "days": days, "ext_days": 0}
            for days in (1.5, -1.5, 9e18, -9e18)]
    yield from request_case(requests, [[i, b, [1, "sam", i, None, None, None], None] for i, b in enumerate(hand, 1)], [])
    for _ in range(140):
        imports = [[i, 1794000000 + i, r.choice([0, 1, 3])] for i in (1, 2)]
        rows = [[i, request(r), who(r, i), r.choice([None, 1, 2, 7])] for i in range(1, r.choice([1, 2, 4]) + 1)]
        yield from request_case(requests, rows, imports)


def request_case(requests, rows, imports):
    db = database()
    n = 0
    for i, at, events in imports:
        put(db, "imports", ("id", "profile_id", "at"), [i, 1, at])
        for _ in range(events):
            n += 1
            put(db, "events", ("id", "profile_id", "import_id"), [n, 1, i])
    for i, body, w, import_id in rows:
        put(db, "records_requests", ("id", "profile_id", *WHO, "body", "import_id"), [i, 1, *w, json.dumps(body), import_id])
    with opened():
        said = [requests.listing(db, 1), requests.listing(db, 1, raw=True)]
    yield line("requests", [rows, imports], said)


def lines():
    r = random.Random(1373)
    yield from problem_lines(r)
    yield from family_lines(r)
    yield from journal_lines(r)
    yield from followup_lines(r)
    yield from request_lines(r)
