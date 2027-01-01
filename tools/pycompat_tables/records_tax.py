"""records_tax: a function of server/appeals.py, server/insurance.py or server/taxreport.py, its arguments as a JSON
list, then what 0.4.2's own code gives for them as JSON. "report" is a tax year's preview, payments.csv and the pages of
summary.pdf as they are drawn."""
import json, random, types, zlib
from datetime import date

from pycompat_tables._costs import AMOUNTS, DAYS, PAYEES, Db, modules, stored, told
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

RULES = ["aca", "medicare", "ma", "partd", "other", "none", "x"]
LEVELS = ["internal", "internal2", "external", "redetermination", "reconsideration", "alj", "council", "court", "plan",
          "ire", "provider", "independent", "x"]
WHEN = ["2026-01-31", "2026-03-02", "2026-08-31", "2026-10-31", "2027-12-31", "2028-02-29", "9999-12-01",
        "0001-01-05", "", "soon", None]
OWN = [None, 1, 30, 180, "72h", 0, 36500, 4000000]


def appeal(chance, keys):
    body = {"rule": chance.choice(RULES[:5]), "level": chance.choice(LEVELS[:10]),
            "status": chance.choice(["drafting", "sent", "sent", "decided", "decided"]),
            "denied": chance.choice(WHEN), "filed": chance.choice(WHEN), "decided": chance.choice(WHEN),
            "outcome": chance.choice(["upheld", "partly", "overturned", ""]),
            "care": chance.choice(["before", "after", "drug", "urgent", ""])}
    if body["rule"] == "other" or not chance.randrange(6):
        body["days"] = {"file": chance.choice(OWN[:4]), "decide": chance.choice(OWN)}
    if not chance.randrange(4):
        body["of"], body["bill"] = "bill", chance.choice([1, 2, 9, None])
        body["rule"] = chance.choice(["none", "other"])
        body["level"] = chance.choice(["provider", "independent"])
    else:
        body["claim"] = chance.choice([*keys, "gone", None])
    if not chance.randrange(3):
        body["prev"] = chance.choice([1, 2, 7])
    return body


def appealed(chance):
    edits = modules()[2]
    events, details, costs, costed = [], {}, [], []
    for n in range(1, chance.randrange(2, 6)):
        events.append({"id": n, "import": 1, "kind": "claim", "t": chance.choice(DAYS), "title": chance.choice(PAYEES)})
        details[str(n)] = {"type": chance.choice(["claim", "claim", "visit"]), "claimId": chance.choice(["", "C0", "C1", "C2"]),
                           "status": chance.choice(["Paid", "Replaced", "Denied"]),
                           "replacedBy": chance.choice(["", "C0", "C1", "C2"]), "provider": chance.choice([*PAYEES, "  "])}
        if chance.randrange(3):
            costs.append({"id": n, "d": events[-1]["t"], "prov": chance.choice(PAYEES)})
            costed.append(n)
    keys = [edits.key_of(e) for e in events]
    rows = [stored(chance, i, appeal(chance, keys)) for i in range(1, chance.randrange(1, 5))]
    data = {"events": events, "details": details, "costs": costs,
            "oop": {"bills": [{"id": 1, "provider": "Dr. Made Up"}, {"id": 2, "provider": " "}]}}
    return {"data": data, "rows": rows, "costed": costed}


def shown(held):
    appeals = modules()[0]
    data = json.loads(json.dumps(held["data"]))
    db = Db({"claim_appeals": held["rows"]})
    for n in held["costed"]:
        db.execute("INSERT INTO events VALUES(?,1,'x')", (n,))
    appeals.annotate(db, 1, data)
    return [data.get("appeals"), list(appeals.claim_providers(data).items())]


def unnamed():
    """A claim replaced by one whose claim id the records don't have"""
    edits = modules()[2]
    events = [{"id": n, "import": 1, "kind": "claim", "t": "2026-03-02", "title": f"Claim {n}"} for n in (1, 2)]
    details = {"1": {"type": "claim", "claimId": "C1", "status": "Replaced", "replacedBy": ""},
               "2": {"type": "claim", "claimId": ""}}
    body = {"rule": "aca", "level": "internal", "status": "drafting", "claim": edits.key_of(events[0])}
    row = [1, body, "sam", 1700000000, None, None]
    return {"data": {"events": events, "details": details, "costs": []}, "rows": [row], "costed": []}


def insurance_plan(chance):
    body = {"name": chance.choice(["Fictional Health", "Examplecare", "Zorb Vision"]),
            "member": chance.choice(["", "M1", "m-2"]), "group": chance.choice(["", "G7"])}
    for key, values in (("kind", ["medical", "dental", "vision", "pharmacy", ""]),
                        ("order", ["primary", "secondary", ""]), ("holder", ["", "Sam Example"]),
                        ("relation", ["self", "spouse", "child", "other", ""]),
                        ("start", ["", "2025-01-01"]), ("end", ["", "2026-11-14", "2026-11-15", "2027-01-01"]),
                        ("rxbin", ["", "610000"]), ("rxpcn", ["", "PCN1"]), ("rxgroup", ["", "RG"]),
                        ("payer", ["", "99999"]), ("website", ["", "https://example.test"]),
                        ("payers", [[], ["Examplecare"], ["Zorb Health Plan", "x"]])):
        if chance.randrange(2):
            body[key] = chance.choice(values)
    body["phones"] = chance.choice([[], [{"label": "Member services", "number": "1-800-555-0100"}],
                                    [{"label": "", "number": "555-0101"}, {"label": "Nurse", "number": "555-0102"}]])
    if chance.randrange(2):
        body["card"] = chance.sample(["kind", "holder", "rx", "payer", "phones", "kind"], chance.randrange(5))
    return body


def plans_rows(chance):
    rows = []
    for i in range(1, chance.randrange(1, 4)):
        files = [chance.choice([None, "a.bin"]), "png", chance.choice([None, "b.bin"]), "jpeg"]
        files[1], files[3] = files[1] if files[0] else None, files[3] if files[2] else None
        rows.append(stored(chance, i, insurance_plan(chance)) + files)
    return rows


def cards(held, today):
    insurance = modules()[3]
    was = insurance.clock.today
    insurance.clock.today = lambda: date.fromisoformat(today)
    try:
        db = Db({"insurance_plans": held})
        return [insurance.listing(db, 1), insurance.card_lines(db, 1)]
    finally:
        insurance.clock.today = was


def claimed(chance):
    costs, details = [], {}
    for n in range(1, chance.randrange(1, 14)):
        costs.append({"id": n, "d": chance.choice([*DAYS, "", None]), "kind": chance.choice(["medical", "pharmacy",
                      "pharmacy", "dental", None]), "ins": chance.choice(["Examplecare", "Insurance", "Zorb  Health",
                      "examplecare", "", None])})
        coverage = {}
        for key, values in (("plan", ["Gold Plan", "gold  plan", "Silver"]), ("payor", ["Examplecare", "Zorb Health"]),
                            ("member", ["M1", "M2", "m-2", ""]), ("group", ["G7", "G8"]), ("rxbin", ["610000"]),
                            ("start", ["2025-01-01", "2025-1-1"]), ("end", ["2026-12-31", "2026-12-31T00:00"]),
                            ("relationship", ["self", "spouse", "common", "child", "parent", "ward"])):
            if not chance.randrange(3):
                coverage[key] = chance.choice(values)
        if coverage:
            details[str(n)] = {"coverage": coverage}
    years = [{"start": f"{2000 + n}-01-01", "end": f"{2000 + n}-12-31"} for n in range(chance.choice([0, 2, 23]))]
    return {"costs": costs, "details": details}, plans_rows(chance) if chance.randrange(2) else [], years


def crowded():
    """More plans and insurers than are suggested or listed"""
    costs = [{"id": n, "d": f"2026-01-{n:02}", "kind": "medical", "ins": f"Insurer {n}"} for n in range(1, 24)]
    details = {str(n): {"coverage": {"member": f"M{n}"}} for n in range(1, 14)}
    return {"costs": costs, "details": details}, [], []


def narrow():
    """Payees that don't fit by less than their last character takes"""
    names = ["i" * n + "\u2153" for n in range(136, 154)]
    pays = [{"d": "2026-03-02", "amount": 1, "payee": name} for name in names]
    pays.append({"d": "2019.04.02", "amount": 1})
    data = {"outOfPocket": {"payments": pays}, "oop": {"payments": [{"i": 0, "receipt": 70}]},
            "details": {"70": {"url": "api/profiles/1/documents/doc70"}}}
    return {"data": data, "documents": [["doc70", "/made/up/doc70", "Tiff-Extra", True]], "year": 2026, "start": 1}


def long_named(name, member):
    """A suggestion from a coverage whose plan and member are `name` and `member` characters long"""
    coverage = {"plan": "n" * name, "member": "m" * member, "group": "g" * member}
    return {"costs": [{"id": 1, "d": "2026-01-02", "ins": "i" * name}], "details": {"1": {"coverage": coverage}}}, [], []


def other_digits():
    """Payments dated in digits of other scripts, whose years are listed"""
    days = ["\u0662\u0660\u0662\u0665-03-02", "\u0968\u0966\u0968\u096a-\u0966\u0969-\u0966\u0968", "2026-03-02"]
    data = {"outOfPocket": {"payments": [{"d": d, "amount": 1} for d in days]}, "oop": {"payments": []}, "details": {}}
    return {"data": data, "documents": [], "year": 2026, "start": 1}


def suggested(data, rows, years):
    insurance = modules()[3]
    return insurance.from_records(data, insurance.listing(Db({"insurance_plans": rows}), 1), years)


NAMES = [*PAYEES, "=HYPERLINK(1)", "+1", "@x", "-y", "Dr. Made-Up, \"The\" Clinic\nAnnex",
         "A very long made up payee name that does not fit in the room the table has for it at all " * 2,
         "W" * 80, "Fictivale " + "\u00bd" * 60, "n" * 50 + "\u00b9\u00b2\u00b3\u2074" * 30,
         "x\u2075y\u00b2z\u207b\u00b9" * 20, "3\u00bc " * 40, "\u4f8b" * 100]


def report(chance, many):
    taxreport = modules()[8]
    pays, said, details, documents = [], [], {}, []
    for i in range(many):
        pays.append({"d": chance.choice([*DAYS, "2026-05-05T10:00:00", "", "next week"]),
                     "amount": chance.choice([*AMOUNTS, -25, 1234567.5, 0.004, None]),
                     "payee": chance.choice(NAMES if many < 40 else NAMES[:8]),
                     "group": chance.choice(["Medical", "Premium", "", "Dental", "=x", None])})
        x = {"i": i, "dup": chance.choice([None] * 7 + [0]), "hsa": chance.choice([None, None, "HSA", "FSA"]),
             "premium": not chance.randrange(4), "src": chance.choice(["typed", "file", "ofx", "records", "x"]),
             "receipt": chance.choice([None, None, 70, 71, 72])}
        if chance.randrange(9):
            said.append(x)
    for n, ext in ((70, "PDF"), (71, "j.p-g"), (72, ""), (73, "png")):
        url = chance.choice([f"api/profiles/1/documents/doc{n}", f"api/profiles/1/documents/doc{n}?x=1",
                             f"api/profiles/12/documents/doc{n}#page", "api/profiles/x/documents/doc70",
                             "https://example.test/doc70"])
        details[str(n)] = {"url": url}
        documents.append([f"doc{n}", f"/made/up/doc{n}", ext, bool(chance.randrange(4))])
    data = {"outOfPocket": {"payments": pays}, "oop": {"payments": said}, "details": details}
    start = chance.choice([1, 1, 4, 7, 12])
    return {"data": data, "documents": documents, "year": chance.choice([2026, 2026, 2025]), "start": start}


def pages(data):
    """The content streams of a PDF as the server writes one"""
    out = []
    for piece in data.split(b"/Filter /FlateDecode")[1:]:
        start = piece.index(b"stream\n") + len(b"stream\n")
        text = zlib.decompressobj().decompress(piece[start:])
        if text.startswith(b"BT "):
            out.append(text.decode("latin-1"))
    return out


def reported(held):
    taxreport = modules()[8]
    db = Db()
    for doc, path, ext, _ in held["documents"]:
        db.execute("INSERT INTO documents VALUES(?,1,?,?)", (doc, path, ext))
    there = {path for _, path, _, exists in held["documents"] if exists}
    was = taxreport.records.served, taxreport.os
    taxreport.records.served = lambda db, pid: json.dumps(held["data"]).encode()
    taxreport.os = types.SimpleNamespace(path=types.SimpleNamespace(isfile=lambda p: p in there))
    try:
        plan = taxreport.plan(db, 1, held["year"], held["start"])
    finally:
        taxreport.records.served, taxreport.os = was
    pdf = taxreport.pdf_bytes(plan)
    return [taxreport.preview(plan), taxreport.years(held["data"], held["start"]),
            taxreport.csv_bytes(plan).decode("utf-8"), pages(pdf)]


def lines():
    modules()
    chance = random.Random("records_tax")
    out = []

    def say(function, args, said):
        out.append(line(function, args, said))

    with told():
        for _ in range(380):
            held = appealed(chance)
            try:
                said = shown(held)
            except (KeyError, ValueError, TypeError, AttributeError):
                continue   # one 0.4.2 can't work a date out of
            say("appeals", [held], said)
        say("appeals", [unnamed()], shown(unnamed()))
        appeals = modules()[0]
        for _ in range(400):
            body = appeal(chance, ["k"])
            try:
                said = [appeals.due(body), appeals.next_level(body)]
            except (KeyError, ValueError, TypeError, AttributeError):
                continue   # a body 0.4.2 can't work a date out of
            say("due", [body], said)
        for _ in range(100):
            rows, today = plans_rows(chance), "2026-11-15"
            say("cards", [rows, today], cards(rows, today))
        for _ in range(100):
            data, rows, years = claimed(chance)
            say("suggested", [data, rows, years], suggested(data, rows, years))
        say("suggested", list(crowded()), suggested(*crowded()))
        for lengths in ((120, 60), (121, 61)):
            say("suggested", list(long_named(*lengths)), suggested(*long_named(*lengths)))
        say("report", [other_digits()], reported(other_digits()))
        say("report", [narrow()], reported(narrow()))
        for many in [0, 1, 2, 3] * 8 + [8, 12, 20, 30, 60, 120]:
            held = report(chance, many)
            say("report", [held], reported(held))
    return out
