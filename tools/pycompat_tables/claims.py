"""claims: a name, its arguments as a JSON list, then what 0.4.2's claims importers give, every file made up.

  uhc, bcbs       [insurer name or null, {file: text}]: detect's score, the files reads names, and the parse: the data as
                  json.dumps writes it, the warnings [kind, text, file] and the files taken; or the refusal's words; or
                  "crash" where Python fails with no words of its own
  stage, voided_note, too_large, currency, category, facility, care, drug, voided, title
                  a function of importers/_claims.py (title: str.title and str.capitalize), with its arguments
  settled         rows of one claim number as [file, day, status, billed, paid, share, words, code, denied], then which
                  of them Claims.settled keeps with whole=False, and what is said of the rest"""
import json, os, random, sys, tempfile

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DATES = ["2026-01-05", "2026-01-05", "2026-02-10", "2025-12-31", "2026-01-05T08:30:00-06:00", "2026-03-01Z"]
ODD_DATES = ["", None, "2026-02-30", "2026-13-01", "January 5", "   ", " 2026-01-05", "20260105", 0, False, [], {},
             "2026-01-05T25:00", "\u0662\u0660\u0662\u0666-\u0660\u0661-\u0660\u0665"]
STATUSES = ["Processed", "Processed", "PAID", "", None, "Denied", "DENIED", "Claim denied", "Voided", "VOID", "void",
            "Cancelled", "canceled", "Canceled by insurer", "Pending", "PENDING_REVIEW", "In Process", "in-progress",
            "inprocess", "under review", "Not yet processed", "not processed", "Received", "Submitted", "Open",
            "Opened", "pend", "pending.", "voidable", "-- void", "_void_", "vo\u0131ded", "Rejected", "not covered",
            "Adjusted", "Reversed", 0]
ODD_STATUSES = [["DENIED"], {"DENIED": 1}, ["x"], {"a": "void"}, 7, True, 1.5]
AMOUNTS = [0, 10, 10.0, 25.5, 100.25, 1234.567, -10, -25.5, "$1,250.00", "($5.00)", "12,50", "12.50", "n/a", "-", "",
           None, {"value": 10}, {"value": "25.50"}, {"value": None}, {}, 0.1, 0.2, 0.7, 2.675, -0.0]
ODD_AMOUNTS = ["abc", "1,2,3", 1e13, -1e13, "1000000000001", True, [10], "1e999", 10 ** 30, {"value": "x"}, "0.1.2"]
PROVIDERS = ["NORTHFIELD CLINIC", "dr. o'hara md", "Lab-Corp of nowhere", "", None, "\u01c6emo \ufb01ne \u03a3\u039f\u03a3",
             "  padded  name ", "ACME EMERGENCY", "radiology associates", "home nurse co", "XYZ PT"]
ODD_NAMES = [0, False, [], {}, 5, ["a"], {"a": 1}, True]
DRUGS = ["OXYCODONE HCL TAB 5MG", "AMOXICILLIN CAP 500 MG", "IBUPROFEN SUSP  100MG/5ML", "INSULIN GLARGINE PEN",
         "ondansetron 4mg", "ZINC OIN", "A-B/C KIT x", "WARFARIN SODIUM TAB-5", "TAB", "X TAB", "X TABLET",
         "HEPARIN LOCK FLUSH SYR 10 ML", "", None, "PROCHLORPERAZINE MALEATE TAB.", "A B TAB", "AB C TAB",
         "VITAMIN D3 \u0663 CAP", "METFORMIN   HCL   TAB   500MG"]
IDS = ["A1", "A2", "B7", "c3", "", None, 5, 5.0, 12, 1.5]
ODD_IDS = [["x"], {"k": 1}, [], {}, True, False, 0]
KEYS = ["k1", "k2", "k3", "", None]
CODES = ["99213", "99285", "J1885", "96413", "77386", "00636", "00891", "00120", "00305", "00362", "00811", "Q2041",
         "85025", "36415", "71046", "93000", "97110", "S9123", "E0114", "A4221", "45378", "G2211", "OPS", "MISC", "", None,
         "0045", "0025", "\u0669\u0669\u0662\u0661\u0663"]
DESCS = ["Office visit est patient", "ROOM AND BOARD", "Chemotherapy admin", "Stem cell harvest", "CAR cell therapy",
         "X-RAY CHEST", "CT scan", "Physical therapy exercise", "blood count complete", "Nurse at home visit",
         "services of a licensed nurse", "Walker", "Biopsy of skin", "radiation treatment", "outpatient services",
         "telephone consult", "Something else entirely with a very long description that goes past seventy characters "
         "and then some more of it to pass the limit of one hundred and forty characters of a line", "", None,
         "caf\u00e9 \u00c9TUDE", "pharmacy charges"]


def pick(chance, usual, odd, rate=0.04):
    return chance.choice(odd if chance.random() < rate else usual)


def put(chance, d, key, value, missing=0.1):
    if chance.random() >= missing:
        d[key] = value


def amount(chance, odd):
    return pick(chance, AMOUNTS, ODD_AMOUNTS, odd)


def uhc_claim(chance, odd):
    c = {}
    put(chance, c, "claimKey", pick(chance, KEYS, ODD_IDS, odd / 4))
    put(chance, c, "claimId", pick(chance, IDS, ODD_IDS, odd / 4))
    put(chance, c, "claimType", chance.choice(["MEDICAL", "MEDICAL", "RX", "RX", "rx", None, 7]))
    put(chance, c, "serviceDate", pick(chance, DATES, ODD_DATES, 0.08 + odd), 0.03)
    if chance.random() < 0.3:
        c["lastServiceDate"] = pick(chance, DATES, ODD_DATES, 0.1)
    put(chance, c, "claimStatus", pick(chance, STATUSES, ODD_STATUSES, odd / 2))
    put(chance, c, "providerName", pick(chance, PROVIDERS, ODD_NAMES, odd))
    if c.get("claimType") == "RX" or chance.random() < 0.1:
        put(chance, c, "medicationName", pick(chance, DRUGS, ODD_NAMES, odd))
        put(chance, c, "prescriptionNumber", chance.choice(["7001", 7001, None, ""]))
    balance = {}
    for key in ("totalBilledAmount", "healthPlanPays", "patientResponsibility"):
        put(chance, balance, key, amount(chance, odd))
    if chance.random() < 0.15:
        balance[chance.choice(["deductible", "appliedToDeductible", "memberDeductibleAmount"])] = amount(chance, odd)
    put(chance, c, "balance", pick(chance, [balance], [None, {}, "x", 5], odd / 3), 0.05)
    return c


def uhc_line(chance, odd):
    ln = {}
    put(chance, ln, "lastServiceDate", pick(chance, DATES, ODD_DATES))
    procs = []
    for _ in range(chance.choice([0, 1, 1, 2])):
        p = {}
        put(chance, p, "code", chance.choice(CODES), 0.05)
        put(chance, p, "description", pick(chance, DESCS, [["a", "list"], 5, {}, []], odd / 3), odd / 4)
        procs.append(p)
    put(chance, ln, "procedures", pick(chance, [procs], [None, "", {}, "x", 3, ["x"]], odd / 3), 0.1)
    if chance.random() < 0.5:
        put(chance, ln, "providedServiceInfo",
            pick(chance, [{"description": chance.choice(DESCS)}, {}], [None, "x", 3], odd / 2))
    adj = {}
    put(chance, adj, "chargedAmount", amount(chance, odd))
    if chance.random() < 0.2:
        adj["deductibleAmount"] = amount(chance, odd)
    put(chance, ln, "serviceAdjudication", pick(chance, [adj], [None, {}, "x"], odd / 3))
    if chance.random() < 0.15:
        denial = chance.choice([{"description": "Not covered"}, {"code": "D1", "n": 1.5}, {"description": ""}, {}])
        ln["deniedClaimInfo"] = pick(chance, [[denial]], [None, "", "x", 3, [1]], odd / 2)
    return ln


def uhc_export(chance, odd):
    claims = [uhc_claim(chance, odd) for _ in range(chance.choice([0, 1, 2, 3, 5, 8]))]
    if claims and chance.random() < 0.3:   # the same claim twice, or taken back
        again = dict(chance.choice(claims))
        if chance.random() < 0.5:
            again["claimStatus"] = chance.choice(["Voided", "Processed", "Pending"])
        elif isinstance(again.get("balance"), dict):
            again["balance"] = {k: -v if isinstance(v, (int, float)) else v for k, v in again["balance"].items()}
        claims.append(again)
    details = {}
    for key in KEYS[:3]:
        if chance.random() < 0.6:
            d = {}
            put(chance, d, "serviceLines",
                pick(chance, [[uhc_line(chance, odd) for _ in range(chance.choice([0, 1, 2, 4]))]],
                     [None, "", {}, "ab", {"a": 1}, 4, [1, "x"]], odd / 3), 0.1)
            put(chance, d, "claimNetworkStatus", chance.choice(["IN", "OUT", None, {"a": 1}]), 0.4)
            details[key] = pick(chance, [{"x": {"healthCareClaimDetails": d}}],
                                [{}, [], "x", {"x": None}, {"x": "y"}, {"x": {"healthCareClaimDetails": "z"}},
                                 {"x": {"healthCareClaimDetails": None}}], odd / 3)
    export = {"list": claims, "healthPlanPays": 0}
    put(chance, export, "details", pick(chance, [details], [None, [], "x", 5], odd / 4), 0.1)
    return export


def bcbs_claim(chance, odd):
    c = {}
    put(chance, c, "claimId", pick(chance, IDS, ODD_IDS, odd / 4))
    put(chance, c, "claimType", chance.choice(["Medical", "Medical", "Pharmacy", "Pharmacy", "pharmacy", None]))
    put(chance, c, "serviceFromDate", pick(chance, DATES, ODD_DATES, 0.08 + odd), 0.03)
    put(chance, c, "claimStatus", pick(chance, STATUSES, ODD_STATUSES, odd / 2))
    for key in ("billedChargeAmount", "bcbsnePaidAmount", "memberPayableAmount"):
        put(chance, c, key, amount(chance, odd))
    if chance.random() < 0.2:
        c["isClaimDenied"] = chance.choice([True, False, 0, 1, "", "no", None, []])
    put(chance, c, "renderingProvider",
        pick(chance, [{"fullName": chance.choice(PROVIDERS)}, {}],
             [None, "x", {"fullName": 5}, {"fullName": 0}, 3], odd / 2), 0.15)
    if c.get("claimType") == "Pharmacy" or chance.random() < 0.1:
        put(chance, c, "drugName", pick(chance, DRUGS, ODD_NAMES, odd))
    if chance.random() < 0.15:
        c["deductibleAmount"] = amount(chance, odd)
    lines = []
    for _ in range(chance.choice([0, 1, 2, 3])):
        ln = {}
        put(chance, ln, "serviceTitle", pick(chance, DESCS, ODD_NAMES, odd / 3), 0.3)
        put(chance, ln, "serviceDescription", chance.choice(DESCS), 0.5)
        put(chance, ln, "procedureCode", pick(chance, CODES, [0, 5], odd / 3))
        put(chance, ln, "billedChargeAmount", amount(chance, odd))
        put(chance, ln, "deniedReasons", chance.choice([["Not covered"], [], None, "x"]), 0.8)
        if chance.random() < 0.2:
            ln["appliedToDeductible"] = amount(chance, odd)
        lines.append(ln)
    put(chance, c, "serviceLines", pick(chance, [lines], [None, "", {}, "ab", 4, [1]], odd / 3), 0.1)
    return c


def bcbs_export(chance, odd):
    claims = [bcbs_claim(chance, odd) for _ in range(chance.choice([0, 1, 2, 3, 5, 8]))]
    if claims and chance.random() < 0.3:
        again = dict(chance.choice(claims))
        if chance.random() < 0.5:
            again["claimStatus"] = chance.choice(["Voided", "Processed", "Pending"])
        else:
            for key in ("billedChargeAmount", "bcbsnePaidAmount", "memberPayableAmount"):
                if isinstance(again.get(key), (int, float)):
                    again[key] = -again[key]
        claims.append(again)
    details = {f"d{i}": c for i, c in enumerate(claims)}
    if chance.random() < 0.05:
        details["n"] = chance.choice([None, 5, "x"])
    return {"details": details, "memberPayableAmount": 0, "billedChargeAmount": 0}


MAKERS = {"uhc": uhc_export, "bcbs": bcbs_export}
NAMES = ["claims.json", "claims.json", "a/claims.json", "export.json", "b/Claims.JSON", "z.json", "a/b/claims.json"]
BROKEN = ['{"claimKey": 1, "healthPlanPays": 2', '{"details": 1, "memberPayableAmount": 1, "serviceFromDate": 1,}',
          '\ufeff{"claimKey":1,"healthPlanPays":1,"list":[]}', '  \u00a0{"claimKey":1,"patientResponsibility":1}',
          '[{"claimKey":1,"healthPlanPays":1}]', '{"claimKey":1,"healthCareClaimDetails":1,"list":{}}',
          '{"details":[],"memberPayableAmount":1,"serviceFromDate":1}', "not json", "",
          '{"claimKey":1,"healthPlanPays":1,"list":' + "[" * 101 + "]" * 101 + "}",
          '{"details":{},"memberPayableAmount":1,"serviceFromDate":1,"x":' + "9" * 5000 + "}",
          '{"claimKey":1,"healthPlanPays":1,"list":[{"claimId":"n","serviceDate":"2026-01-01","balance":'
          '{"totalBilledAmount":NaN,"healthPlanPays":Infinity,"patientResponsibility":1e999}}]}']


def upload(chance, name, odd):
    """A made upload of the insurer's: {file: text}"""
    def written(export):
        return json.dumps(export, ensure_ascii=chance.random() < 0.5, indent=chance.choice([None, 1]))
    first = MAKERS[name](chance, odd)
    files = {chance.choice(NAMES): written(first)}
    if chance.random() < 0.35:   # a second export that has some of the same claims, as they were or changed
        second = json.loads(json.dumps(first))
        claims = second["list"] if name == "uhc" else [c for c in second["details"].values() if isinstance(c, dict)]
        for c in claims:
            if chance.random() < 0.4:
                c["claimStatus"] = chance.choice(["Voided", "Pending", "Processed", "Denied"])
            if chance.random() < 0.2:
                where = c.get("balance") if name == "uhc" else c
                if isinstance(where, dict):
                    where["patientResponsibility" if name == "uhc" else "memberPayableAmount"] = amount(chance, odd)
        if claims and chance.random() < 0.3:
            extra = MAKERS[name](chance, odd)
            if name == "uhc":
                second["list"] = second["list"] + extra["list"]
            else:
                second["details"].update({f"e{k}": v for k, v in extra["details"].items()})
        files[chance.choice(NAMES)] = written(second)
    if chance.random() < 0.06:
        files[chance.choice(NAMES)] = chance.choice(BROKEN)
    if chance.random() < 0.02:
        files = {rel: text[:chance.randrange(len(text) + 1)] for rel, text in files.items()}
    return files


def kind_of(w, common):
    if isinstance(w, common.NotRead):
        return ["notread", str(w), w.file]
    return ["check" if isinstance(w, common.Check) else "plain", str(w)]


def parsed(module, common, insurer, files):
    """What the importer says of an upload"""
    with tempfile.TemporaryDirectory() as work:
        paths = {}
        for rel, text in files.items():
            paths[rel] = os.path.join(work, rel)
            os.makedirs(os.path.dirname(paths[rel]), exist_ok=True)
            with open(paths[rel], "wb") as f:
                f.write(text.encode("utf-8"))
        score, reads = module.detect(paths), sorted(module.reads(paths))
        try:
            with common.reading_heard() as reading:
                out = module.parse(paths, insurer)
            said = {"data": json.dumps(out["data"], separators=(",", ":")),
                    "warnings": [kind_of(w, common) for w in out["warnings"]], "took": sorted(reading.read)}
        except ValueError as e:
            said = {"refused": str(e)}
        except Exception:   # weakened: what Python fails on with no words is recorded as that
            said = "crash"
        return [score, reads, said]


def settled_rows(chance):
    """Rows of one claim number's lines, alike enough that they meet"""
    rows = []
    for _ in range(chance.choice([1, 2, 2, 3, 3, 4, 5, 7])):
        rows.append([chance.choice(["a", "b", "b", "c"]), chance.choice(["d1", "d1", "d1", "d2"]),
                     chance.choice(["Paid", "Paid", "Voided", "Pending", "", "Denied"]),
                     chance.choice([None, 0.0, 10.0, 10.0, 20.0, -10.0]), chance.choice([None, 0.0, 5.0]),
                     chance.choice([None, 0.0, 2.0, 2.0, -2.0]), chance.choice(["", "Office  visit", "office visit", "Lab"]),
                     chance.choice(["", "99213", "99213"]), chance.random() < 0.1])
    return rows


def settled(claims_of, rows):
    came = [(r[0], dict(zip(("t", "status", "billed", "paid", "owe", "desc", "code", "denied"), r[1:]))) for r in rows]
    claims = claims_of.Claims("uhc")
    claims.over(came)
    kept = {id(r) for r in claims.settled(came, whole=False)}
    return [[at for at, (_, r) in enumerate(came) if id(r) in kept],
            [["check" if type(w).__name__ == "Check" else "plain", str(w)] for w in claims.left_out()]]


def row(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import _claims, claims_bcbs, claims_uhc, common
    chance = random.Random("claims")
    modules = {"uhc": claims_uhc, "bcbs": claims_bcbs}
    out = []
    for name, module in modules.items():
        with open(os.path.join(ROOT, "tests", "fixtures", "importers", name, "member-export", "claims.json"),
                  encoding="utf-8") as f:
            files = {"claims.json": f.read()}
        out.append(row(name, [None, files], parsed(module, common, None, files)))
        for i in range(130):
            files = upload(chance, name, [0.0, 0.03, 0.12][i % 3])
            insurer = chance.choice([None, None, None, "Northfield Health", ""])
            out.append(row(name, [insurer, files], parsed(module, common, insurer, files)))

    for status in STATUSES + ODD_STATUSES + ["  void", "(cancelled)", "cancel", "cancellation", "voiding",
                                             "\u0130n process", "in  process", "in_review", "\u017fubmitted",
                                             "processing fee", "reprocessing", "under_review", "not_yet_processed"]:
        out.append(row("stage", [status], _claims.stage(status)))
    for n in (1, 2, 1000):
        out.append(row("voided_note", [n], _claims.voided_as_zero(n)))
        out.append(row("too_large", [n], _claims.too_large_left_out(n)))
    for codes in ([], ["USD"], ["EUR"], ["USD", "GBP", "EUR"], ["GBP", "CHF"], ["ZZZ", "AAA", "BBB", "CCC", "DDD", "EEE"],
                  ["eur", "EURO", "", "JPY"], ["\u00c9UR"]):
        said = _claims.currency_said(set(codes))
        out.append(row("currency", [codes], said and str(said)))
    for _ in range(300):
        code = chance.choice(CODES + ["9922", "99221", "99211", "992", "J", "q2056x", "78815", "54321", "T1000", "C"])
        desc = " ".join(chance.choice(DESCS + ["pet", "ct", "gait", "office o/p", "blood sample", "registered nurse",
                                               "services of a registered practical", "home", "nurse"]) or ""
                        for _ in range(chance.choice([0, 1, 2])))
        out.append(row("category", [code, desc], _claims.code_category(code, desc)))
    for _ in range(200):
        lines_ = []
        for _ in range(chance.choice([0, 1, 2, 3, 5])):
            ln = {}
            put(chance, ln, "code", pick(chance, CODES, [5, 0, [], "00xxx"]))
            put(chance, ln, "desc", pick(chance, DESCS, [5, 0, ["a"]]))
            put(chance, ln, "billed", chance.choice([0.0, 10.0, 25.0, -5.0, None]), 0.1)
            lines_.append(ln)
        title, prov = chance.choice(DESCS + [["CT"]]), chance.choice(PROVIDERS)
        stays = [chance.choice([["2026-01-01", "2026-01-10"], ["2026-02-10", "2026-02-10"]])
                 for _ in range(chance.choice([0, 1, 2]))]
        events = [{"k": "stay", "t": a + "T12:00:00", "end": b + "T12:00:00"} for a, b in stays]
        kind, date = chance.choice(["medical", "medical", "medical", "pharmacy"]), chance.choice(DATES + [""])
        try:
            said = _claims.care_category(kind, title, lines_, prov, date, events)
        except Exception:   # weakened: as above
            said = "crash"
        try:
            facility = _claims.is_facility(lines_)
        except Exception:   # weakened: as above
            facility = "crash"
        out.append(row("care", [kind, title, lines_, prov, date, stays], said))
        out.append(row("facility", [lines_], facility))
    for drug in DRUGS:
        out.append(row("drug", [drug or ""], _claims.nice_drug(drug)))
    words = ["OXY", "HCL", "A1", "A-B/C", "B", "b", "TAB", "CAP", "SOL", "INJ", "SUSP", "CRE", "OIN", "PAK", "KIT",
             "POW", "SYR", "PEN", "TABS", "CAP.", "5MG", "-", "/", "X_", "\u00c9", "I\u0130", "\u03a3", "o'neil",
             "mcx2y", "\u01c4", "\u00df", "\ufb01", "TAB-2", "SOL\u0301", "PEN_1"]
    for _ in range(250):
        drug = chance.choice([" ", "  ", "\t", "\u00a0"]).join(
            chance.choice(words) for _ in range(chance.randrange(6)))
        out.append(row("drug", [drug], _claims.nice_drug(drug)))
    for _ in range(300):
        status = chance.choice(["void", "paid", "Cancelled"])
        rows = [(chance.choice(["d1", "d2"]), chance.choice([None, 5.0, -5.0, 0.0, -0.0]),
                 chance.choice([None, 1.0, -1.0, 0.0])) for _ in range(chance.randrange(4))]
        day, billed, owe = (chance.choice(["d1", "d2"]), chance.choice([None, 5.0, -5.0, 0.0]),
                            chance.choice([None, 1.0, -1.0, 0.0]))
        out.append(row("voided", [status, day, billed, owe, rows],
                       _claims.voided(status, day, billed, owe, _claims.negatives(rows))))
    # every character title() writes another way than upper(), and every cased one that is passed over otherwise
    special = [chr(p) for p in range(0x110000) if not 0xD800 <= p <= 0xDFFF and chr(p).title() != chr(p).upper()]
    passed = [chr(p) for p in range(0x110000) if not 0xD800 <= p <= 0xDFFF and (chr(p) + "a").title().endswith("a")
              and (chr(p) + "\u03a3").lower().endswith("\u03c3")]
    texts = [" ".join(special), "".join(c + "a " for c in passed)]
    letters = "aAbB \u03a3\u03c3'.-_1\u02b0\u0345\u0301\u01c4\u01c6\u00df\ufb00\u0130\u10d0\u1c90\u1f80\U00010400\u0378"
    texts += ["".join(chance.choice(letters) for _ in range(chance.randrange(12))) for _ in range(500)]
    for text in texts:
        out.append(row("title", [text], [text.title(), text.capitalize()]))
    pended = [["a", "d1", "Pending", 0.0, 0.0, 0.0, "", "", False], ["b", "d1", "Paid", 50.0, 40.0, 10.0, "", "", False]]
    chance = random.Random("claims settled")   # its own, so that the rows above stay as they are
    for rows in [pended, pended[::-1]] + [settled_rows(chance) for _ in range(400)]:
        out.append(row("settled", [rows], settled(_claims, rows)))
    return out
