"""records_money: a function of server/oop.py, its arguments as a JSON list, then what 0.4.2's own code gives for them
as JSON. "oop" is oop.annotate over a profile's records, marks, bills and plan years."""
import json, random
from datetime import date, timedelta

from pycompat_tables._costs import AMOUNTS, DAYS, PAYEES, Db, modules, stored, told
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

NUMBERS = [None, True, False, "5", [], 0, -0.0, 5, -5, 25.0, 2.675, 0.125, 1.005, 0.005, -0.005, 12.344999, 1e12,
           1e12 + 1, -1e12, 1e13, 1e300, 1e307, float("nan"), float("inf"), float("-inf"), 10 ** 400, -10 ** 400,
           0.1, 0.2, 4503599627370.495]
ACCOUNTS = [None, "", "Checking", "HSA", "My Health  Savings", "flexible spending card", "FSA-2", "hsafe", 5]
GROUPS = [None, "", "Medical", "Insurance premium", "PREMIUMS", "Dental", "=Other", 7]


def payment(chance):
    p = {"d": chance.choice(DAYS), "amount": chance.choice([*AMOUNTS, *AMOUNTS, -25, -40.0, 0]),
         "payee": chance.choice(PAYEES)}
    for key, values in (("group", GROUPS), ("account", ACCOUNTS), ("memo", ["", "copay", "Copay ", "ref 1234"]),
                        ("hsa", ["HSA", "FSA", "no"]), ("via", ["1", "2/1"]), ("key", ["qif:a", "ofx:1:77", "hand:1",
                        "payments-ofx:12:9", "payments-csv:aa", "payments-qif:x"])):
        if not chance.randrange(4):
            p[key] = chance.choice(values)
    if not chance.randrange(25):
        p.pop(chance.choice(["d", "amount", "payee"]))
    return p


def claim(chance, n):
    """(event, cost row, details)"""
    day, provider = chance.choice(DAYS), chance.choice(PAYEES)
    event = {"id": n, "import": 1, "kind": "claim", "t": day, "title": provider or "Claim"}
    billed = chance.choice(AMOUNTS) * chance.choice([1, 2, 4])
    row = {"id": n, "d": day, "prov": provider, "billed": billed, "paid": chance.choice([0, 20.0, billed]),
           "owe": chance.choice([*AMOUNTS, 0, 0.001, -25]), "ded": chance.choice([0, 10.0, 25]),
           "status": chance.choice(["Paid", "Paid", "Processed", "Denied", "Voided", "Reversed", "Replaced", ""]),
           "kind": chance.choice(["medical", "medical", "pharmacy", "dental"]), "ins": "Examplecare"}
    if not chance.randrange(12):
        row["prov"], row["title"] = "", provider
    details = {"type": "claim", "claimId": f"C{chance.randrange(4)}"}
    return event, row, details


def scenario(chance):
    appeals, costplan, edits, insurance, lookmarks, oop, security, stale, taxreport = modules()
    claims = [claim(chance, n) for n in range(1, chance.randrange(1, 6))]
    pays = [payment(chance) for _ in range(chance.randrange(6))]
    if pays and not chance.randrange(3):   # the same payment from another import
        pays.append({**chance.choice(pays), "d": chance.choice(DAYS)})
    events = [c[0] for c in claims]
    if not chance.randrange(4):
        events.append({"id": 40, "import": 1, "kind": "document", "t": "2026-01-02", "title": "Receipt"})
        if pays:
            pays[0]["receipt"] = edits.key_of(events[-1])
    formats = ["manual", "payments-csv", "payments-firefly", "payments-ofx", "payments-qif", "sanguity", "ccda"]
    data = {"imports": {str(n): {"format": chance.choice(formats)} for n in (1, 2, 3)},
            "events": events, "details": {str(c[0]["id"]): c[2] for c in claims}, "costs": [c[1] for c in claims],
            "outOfPocket": {"payments": pays}}
    imps = [chance.choice([1, 1, 2, 3, None]) for _ in pays]
    keys = [edits.key_of(c[0]) for c in claims] or ["none"]
    bills = []
    for i in range(1, chance.choice([1, 1, 2, 3, 4])):
        body = {"service": chance.choice(DAYS), "provider": chance.choice(PAYEES) or "Made Up",
                "amount": chance.choice(AMOUNTS)}
        if not chance.randrange(3):
            body["claim"] = chance.choice([*keys, "", "gone"])
        if not chance.randrange(6):
            body["due"] = chance.choice(DAYS)
        bills.append(stored(chance, i, body))
    plans = []
    for i in range(1, chance.choice([1, 1, 2, 3])):
        body = {"start": chance.choice(["2026-01-01", "2025-07-01", "2024-02-29", "2027-01-01"]),
                "deductible": chance.choice([0, 50.0, 500]), "oop": 3000.0}
        if not chance.randrange(3):
            body["familyDeductible"], body["familyOop"] = 100.0, 6000.0
        plans.append(stored(chance, i, body))
    marks = {}
    for _ in range(chance.choice([0, 0, 0, 1, 2, 4])):
        value = {}
        if pays and chance.randrange(3):
            key = oop.payment_key(chance.choice(pays))
            if not chance.randrange(2):
                value["claim"] = chance.choice([*keys, "", "gone"])
            if not chance.randrange(3):
                value["same"] = chance.choice([True, False])
        else:
            key = chance.choice(keys)
        if not value or not chance.randrange(3):
            value["hsa"] = chance.choice(["HSA", "FSA", ""])
        marks[key] = value
    looked = []
    if pays and claims and not chance.randrange(5):
        looked.append(lookmarks.target("payment", oop.payment_key(chance.choice(pays)), chance.choice(keys)))
    return {"data": data, "imps": imps, "marks": list(marks.items()), "bills": bills, "plans": plans,
            "looked": looked}


# few of each, close together: payees that share words, sums that add up to one another, days at a window's edges
CLOSE_PAYEES = ["Fictivale Clinic", "Fictivale Family Clinic", "Zorb Lab", "Zorb Dental Group", "Vex Ada Lum Orb",
                "Orb", "Lum Imaging", "Made Up ENT", "Pharmacy", ""]
CLOSE_SUMS = [40, 40, 40.0, 20, 20, 60, 80, 100, 50, 10, 10.01, 0.01, 40.2, 40.004, -40, -20, 0]
CLOSE_DAYS = [0, 0, 0, 1, 1, 2, 3, 4, -2, -3, -4, 179, 180, 181]
MEMOS = ["", "", "ref 12345", "Ref  12345", "invoice 7", "invoice", "check \u0663"]


def near(chance, base=date(2026, 3, 2)):
    return (base + timedelta(chance.choice(CLOSE_DAYS))).isoformat()


def spoiled(held, chance):
    """`held` with some claims voided at $0 or of a date that can't be read, and its bills linked to claims"""
    keys = []
    for row, event in zip(held["data"]["costs"], held["data"]["events"]):
        keys.append(modules()[2].key_of(event))
        how = chance.randrange(3)
        if how == 0:
            row.update(status=chance.choice(["Voided", "cancelled"]), owe=0, billed=0, paid=0)
        elif how == 1:
            row["d"] = chance.choice(["soon", "2026-13-45", ""])
    for bill in held["bills"]:
        if keys and chance.randrange(2):
            bill[1]["claim"] = chance.choice(keys)
    return held


def close(chance):
    """A scenario in which much could be much else"""
    appeals, costplan, edits, insurance, lookmarks, oop, security, stale, taxreport = modules()
    events, costs, details = [], [], {}
    for n in range(1, chance.choice([2, 2, 3, 4, 6])):
        provider = chance.choice(CLOSE_PAYEES[:9])
        day = near(chance)
        events.append({"id": n, "import": 1, "kind": "claim", "t": day, "title": f"{provider} {n}"})
        details[str(n)] = {"type": "claim", "claimId": f"C{n}"}
        owe = chance.choice([40, 40, 20, 60, 80, 10.01, 40.2, -40, -20])
        costs.append({"id": n, "d": day, "prov": provider, "billed": chance.choice([40, 50, 100, 200, 25]),
                      "paid": chance.choice([0, 0, 60]), "owe": owe, "ded": chance.choice([0, 10]),
                      "status": chance.choice(["Paid", "Paid", "Denied", "Voided"]),
                      "kind": chance.choice(["medical", "pharmacy"])})
    keys = [edits.key_of(e) for e in events] or ["none"]
    pays = []
    one = chance.choice(CLOSE_PAYEES)
    for i in range(chance.choice([1, 2, 3, 3, 4, 6, 9])):
        p = {"d": near(chance), "amount": chance.choice(CLOSE_SUMS),
             "payee": one if chance.randrange(2) else chance.choice(CLOSE_PAYEES)}
        if pays and not chance.randrange(3):
            p = {**chance.choice(pays), "d": near(chance)}
        if not chance.randrange(3):
            p["memo"] = chance.choice(MEMOS)
        if not chance.randrange(4):
            p["key"] = chance.choice([f"qif:{i}", f"payments-csv:{i}", f"payments-ofx:1:{i}", f"manual:h:ab12:{i}",
                                      "manual:h:ab12", f"manual:h:cd34:{i}", "qif:same"])
        if not chance.randrange(6):
            p["group"] = chance.choice(["Premium", "Medical"])
        if not chance.randrange(8):
            p["hsa"] = chance.choice(["HSA", "FSA"])
        if not chance.randrange(12):
            p["claim"] = chance.choice(keys)
        pays.append(p)
    data = {"imports": {"1": {"format": "manual"}, "2": {"format": "payments-qif"}, "3": {"format": "payments-qif"},
                        "4": {"format": "payments-csv"}},
            "events": events, "details": details, "costs": costs, "outOfPocket": {"payments": pays}}
    if pays and not chance.randrange(5):
        data["events"] = events + [{"id": 40, "import": 1, "kind": "document", "t": "2026-03-02", "title": "Receipt"}]
        chance.choice(pays)["receipt"] = edits.key_of(data["events"][-1])
    imps = [chance.choice([1, 2, 2, 3, 3, 4, None]) for _ in pays]
    bills = []
    for i in range(1, chance.choice([1, 1, 2, 2, 3, 4])):
        body = {"service": near(chance), "provider": chance.choice(CLOSE_PAYEES[:9]),
                "amount": chance.choice([40, 40, 80, 100, 50, 20, 60, 10.01, 40.2, 400, 0])}
        if not chance.randrange(4):
            body["claim"] = chance.choice([*keys, ""])
        bills.append(stored(chance, i, body))
    plans = []
    if not chance.randrange(8):
        plans.append(stored(chance, 1, {"start": chance.choice(["2026-03-02", "9998-03-01", "9999-03-01",
                                                                "2024-02-29"]), "deductible": 100.0, "oop": 500.0}))
    marks = {}
    for _ in range(chance.choice([0, 0, 1, 2, 3, 5])):
        if pays and chance.randrange(4):
            key, value = oop.payment_key(chance.choice(pays)), {}
            kind = chance.randrange(4)
            if kind == 0:
                value["claim"] = chance.choice([*keys, ""])
            elif kind == 1:
                value["same"] = chance.choice([True, False])
            elif kind == 2:
                value["hsa"] = chance.choice(["HSA", ""])
            else:
                value = {"claim": chance.choice(keys), "hsa": ""}
        else:
            key, value = chance.choice(keys), {"hsa": chance.choice(["HSA", "FSA"])}
        marks[key] = value
    looked = []
    if pays and not chance.randrange(6):
        looked.append(lookmarks.target("payment", oop.payment_key(chance.choice(pays)), chance.choice(keys)))
    return {"data": data, "imps": imps, "marks": list(marks.items()), "bills": bills, "plans": plans,
            "looked": looked}


def edge(claims, pays=(), bills=(), imports=("manual", "payments-qif")):
    """A scenario written out. `claims`: (provider, owe, billed), all of one day; `pays`: (day, amount, payee, import);
    `bills`: (provider, amount)."""
    events = [{"id": n, "import": 1, "kind": "claim", "t": "2026-03-02", "title": f"{c[0]} {n}"}
              for n, c in enumerate(claims, 1)]
    costs = [{"id": n, "d": "2026-03-02", "prov": provider, "billed": billed, "paid": 0, "owe": owe, "ded": 0,
              "status": "Paid", "kind": "medical"} for n, (provider, owe, billed) in enumerate(claims, 1)]
    data = {"imports": {str(n): {"format": f} for n, f in enumerate(imports, 1)}, "events": events,
            "details": {str(e["id"]): {"type": "claim"} for e in events}, "costs": costs,
            "outOfPocket": {"payments": [{"d": d, "amount": a, "payee": who} for d, a, who, _ in pays]}}
    held = [stored(random.Random(n), n, {"service": "2026-03-02", "provider": who, "amount": amount})
            for n, (who, amount) in enumerate(bills, 1)]
    return {"data": data, "imps": [p[3] for p in pays], "marks": [], "bills": held, "plans": [], "looked": []}


def edges():
    # two claims of the day ask the same: the bill is the first's
    yield edge([("Zorb Lab", 10, 10), ("Zorb Lab", 60, 100), ("Zorb Lab", 60, 100)], bills=[("Zorb Lab", 90)])
    # a share paid in parts to its last cent
    yield edge([("Zorb Lab", 10.01, 40)], pays=[("2026-03-03", 10, "Zorb Lab", 1), ("2026-03-04", 0.01, "Zorb Lab", 1)])
    # one kind of place, two names: not one payment
    yield edge([], pays=[("2026-03-03", 10, "Zorb Lab", 1), ("2026-03-04", 10, "Vex Lab", 2)])
    # a bill over twice what is left looks past the claim another bill took
    yield edge([("Zorb Lab", 10, 10), ("Zorb Lab", 60, 100)], bills=[("Zorb Lab", 100), ("Zorb Lab", 90)])
    # a claim taken back in part takes that much off the one before
    yield edge([("Zorb Lab", 40, 40), ("Zorb Lab", -30, -30)])


def one(n, provider, owe, billed, **more):
    """An event, its Costs row and its details, found by the key ev:<n>"""
    day = more.get("d", "2026-03-02")
    event = {"id": n, "import": 1, "kind": "claim", "key": f"ev:{n}", "t": day, "title": f"{provider} {n}"}
    row = {"id": n, "d": day, "prov": provider, "billed": billed, "paid": 0, "owe": owe, "ded": 0, "status": "Paid",
           "kind": "medical", **more}
    return event, row, {"type": "claim"}


def made(claims=(), pays=(), bills=(), imports=("manual", "payments-qif", "payments-qif")):
    """A scenario of `one`'s claims, payments as they are (each with its "imp") and bills' bodies"""
    data = {"imports": {str(n): {"format": f} for n, f in enumerate(imports, 1)}, "events": [c[0] for c in claims],
            "details": {str(c[0]["id"]): c[2] for c in claims}, "costs": [c[1] for c in claims],
            "outOfPocket": {"payments": [{k: v for k, v in p.items() if k != "imp"} for p in pays]}}
    held = [stored(random.Random(n), n, {"service": "2026-03-02", **body}) for n, body in enumerate(bills, 1)]
    return {"data": data, "imps": [p.get("imp", 1) for p in pays], "marks": [], "bills": held, "plans": [],
            "looked": []}


def paid(amount, payee="Zorb Lab", d="2026-03-04", **more):
    return {"d": d, "amount": amount, "payee": payee, **more}


def rare_edges():
    bill = {"provider": "Zorb Lab"}
    # a claim a person linked a bill to is read from its row, though voided at $0 or of a date that can't be read
    for more in ({"status": "Voided"}, {"d": "2026-13-45"}, {"d": "soon"}):
        owe = 0 if "status" in more else 40
        yield made([one(1, "Zorb Lab", owe, owe, **more)], bills=[{**bill, "amount": 50, "claim": "ev:1"}])
    # a voided $0 claim is no bill's; one that asks nothing is taken by a bill far over it; one not covered at all
    yield made([one(1, "Zorb Lab", 0, 0, status="Voided")], bills=[{**bill, "amount": 50}])
    yield made([one(1, "Zorb Lab", 0, 0)], bills=[{**bill, "amount": 90}])
    yield made([one(1, "Zorb Lab", 0, 100)], bills=[{**bill, "amount": 100}])
    # a bill whose claim lists no share takes its payment itself
    yield made([one(1, "Zorb Lab", 0, 100, status="Denied")], [paid(40)], [{**bill, "amount": 40, "claim": "ev:1"}])
    # of a claim and a bill of one day, the claim is paid in parts first
    yield made([one(1, "Zorb Lab", 40, 90), one(2, "Zorb Lab", 0, 100, status="Denied")], [paid(15), paid(25)],
               [{**bill, "amount": 40, "claim": "ev:2"}])
    # the letters Python's re.I reads as "s" and "i", and underscores in a status
    yield made([one(1, "Zorb Lab", 40, 40)], [paid(40, group="Prem\u0131um"), paid(7, account="H\u017fA"),
                                              paid(8, account="Flex\u0131ble \u017fpend\u0131ng"),
                                              paid(9, account="Health_\u017fav\u0131ngs")])
    for status in ("not_covered", "NOT_COVERED", "den\u0131ed", "reje\u017fted"):
        yield made([one(1, "Zorb Lab", 40, 100, status=status)], bills=[{**bill, "amount": 100, "claim": "ev:1"}])
    for status in ("vo\u0131ded", "cancelled", "not_voided"):
        yield made([one(1, "Zorb Lab", 0, 0, status=status)], bills=[{**bill, "amount": 50}])
    # no money and less than none are one amount
    yield made(pays=[paid(0.0, "Zorb Lab", memo="ref 1", imp=2), paid(-0.0, "Zorb Lab", "2026-03-05", memo="ref 1",
                                                                      imp=3)])


def limit(spec):
    """A scenario from a short form, each count written out. "claims": [day, provider, owe, billed, how many]; "pays":
    [how many, day, amount, payee, import, claim linked or null]; "bills": [provider, amount]."""
    claims = []
    for day, provider, owe, billed, count in spec["claims"]:
        claims += [one(len(claims) + 1 + k, provider, owe, billed, d=day) for k in range(count)]
    pays = []
    for count, day, amount, payee, imp, linked in spec["pays"]:
        more = {} if linked is None else {"claim": f"ev:{linked}"}
        pays += [paid(amount, payee, day, imp=imp, key=f"p:{len(pays) + k}", **more) for k in range(count)]
    bills = [{"provider": provider, "amount": amount} for provider, amount in spec["bills"]]
    return made(claims, pays, bills)


def told_of(spec):
    """What a limit changes: each bill's payments, each claim's, and each payment that is another again"""
    oop = annotated(limit(spec))
    return {"bills": [[b["id"], b["payments"]] for b in sorted(oop["bills"], key=lambda b: b["id"])],
            "claims": [[c["id"], c["by"]] for c in oop["claims"] if c["by"]],
            "dups": [[p["i"], p["dup"]] for p in oop["payments"] if p["dup"] is not None]}


def limits():
    """One case on each side of each limit"""
    d, later = "2026-03-02", "2026-03-04"
    # MAX_NAME: the payee's word ends at the 4096th character, or one past it
    for dashes in (4091, 4092):
        yield {"claims": [[d, "-" * dashes + "quill", 40, 90, 1]], "pays": [[1, later, 40, "Quill", 1, None]],
               "bills": []}
    # MAX_WORDS: the word in common is the 32nd, or the 33rd
    for before in (31, 32):
        words = " ".join(f"w{n:02}" for n in range(before))
        yield {"claims": [[d, words + " quill", 40, 90, 1]], "pays": [[1, later, 40, "Quill", 1, None]], "bills": []}
    # MAX_PARTS: the last part is the 1000th payment looked at, or the 1001st
    for between in (998, 999):
        yield {"claims": [], "bills": [["Zorb", 10.01]],
               "pays": [[1, "2026-03-03", 10, "Zorb", 1, None], [between, later, 7, "Zorb", 1, None],
                        [1, "2026-03-05", 0.01, "Zorb", 1, None]]}
    # MAX_SAME: the same payment again is the 64th after it of its amount, or the 65th
    for between in (63, 64):
        yield {"claims": [], "bills": [],
               "pays": [[1, d, 10, "Zorb", 2, None], [between, d, 10, "Vex", 2, None], [1, d, 10, "Zorb", 3, None]]}
    # MAX_BACK: a claim settled before its last 12 linked payments, or its last 13
    for free in (9800, 9900):
        yield {"claims": [[d, "Zorb", 10000, 20000, 1]], "bills": [],
               "pays": [[14, "2026-03-03", 100, "Zorb", 1, 1], [1, "2026-03-20", free, "Zorb", 1, None]]}
    # MAX_LOOKS: 199 claims that look at 1000 payments each leave the next its looks, 200 leave it none
    for before in (199, 200):
        yield {"claims": [[d, "Zorb", 1000.5, 2000, before], [d, "Zorb", 6, 9, 1]], "bills": [],
               "pays": [[1000, later, 3, "Zorb", 1, None]]}
    # and with one look left, after 999 more, the next still has its turn
    yield {"claims": [[d, "Zorb", 1000.5, 2000, 199], [d, "Vex", 1000.5, 2000, 1], [d, "Zorb", 6, 9, 1]], "bills": [],
           "pays": [[1000, later, 3, "Zorb", 1, None], [999, later, 3, "Vex", 1, None]]}


# the close scenarios that each reach a rule the others don't, by their seeds
CLOSE = [126, 176, 394, 518, 678, 833, 1174, 1461, 2451, 3241, 3601, 4090, 4640, 4714, 4875, 4910, 5010, 5040,
         5528, 6396, 6436, 6471, 6777, 6930, 7078, 7702]


def annotated(held):
    oop = modules()[5]
    data = json.loads(json.dumps(held["data"]))
    db = Db({"cost_plans": held["plans"], "cost_bills": held["bills"]}, held["marks"], held["looked"])
    oop.annotate(db, 1, data, held["imps"])
    return data.get("oop")


def stamped(chance):
    """Payments as an export holds them, and the import each came from"""
    pays = [chance.choice([payment(chance), {**payment(chance), "via": chance.choice(["", None, 0, "3", "4/1"])},
                           "x"]) for _ in range(chance.randrange(4))]
    return pays, [chance.choice([1, 2, None]) for _ in range(chance.randrange(4))]


def huge(chance):
    """Records with amounts among them that no sum can take"""
    def row():
        keys = chance.sample(["billed", "paid", "owe", "ded", "amount", "other"], 3)
        return {k: chance.choice(NUMBERS) for k in keys}
    detail = {"type": chance.choice(["claim", "claim", "visit"]), **row(), "lines": [row(), 5]}
    return {"costs": [row(), 5], "outOfPocket": {"payments": [row()]}, "details": {"1": detail, "2": "x"}}


def lines():
    appeals, costplan, edits, insurance, lookmarks, oop, security, stale, taxreport = modules()
    chance = random.Random("records_money")
    out = []

    def say(function, args, said):
        out.append(line(function, args, said))

    from server import records
    with told():
        for x in NUMBERS:
            say("money", [x], oop._money(x))
            held = isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) <= 1e12
            say("cents", [x], oop._cents(oop._money(x)) if held else None)
        for _ in range(300):
            values = [oop._money(chance.choice([*AMOUNTS, 0.1, 0.2, 0.7, -0.1, -25, 1e12, -1e12, 0.01]))
                      for _ in range(chance.randrange(9))]
            say("sum", [values], [sum(values), round(sum(values), 2)])
        for _ in range(300):
            p = payment(chance)
            if not chance.randrange(6):
                p["amount"] = chance.choice(NUMBERS)
            if not chance.randrange(8):
                p["key"] = chance.choice(["", "  ", 5, None])
            key = oop.payment_key(p)
            say("key", [p], key)
            f = [chance.choice(["payments-csv", "payments-ofx", "manual", "ccda", ""]), key]
            say("source", f, oop.source(*f))
        for _ in range(230):
            held = scenario(chance)
            say("oop", [held], annotated(held))
        for held in rare_edges():
            say("oop", [held], annotated(held))
        for spec in limits():
            say("limit", [spec], told_of(spec))
        for seed in range(30):
            held = spoiled(close(random.Random(f"records_money voided {seed}")),
                           random.Random(f"records_money spoil {seed}"))
            say("oop", [held], annotated(held))
        for held in edges():
            say("oop", [held], annotated(held))
        for seed in CLOSE:
            held = close(random.Random(f"records_money close {seed}"))
            say("oop", [held], annotated(held))
        for _ in range(60):
            pays, imps = stamped(chance)
            data = {"outOfPocket": {"payments": json.loads(json.dumps(pays))}}
            oop.stamp(data, imps)
            say("stamp", [pays, imps], data["outOfPocket"]["payments"])
        for _ in range(60):
            data = huge(chance)
            held = json.loads(json.dumps(data))
            records._no_huge_money(held)
            say("huge", [data], held)
    return out
