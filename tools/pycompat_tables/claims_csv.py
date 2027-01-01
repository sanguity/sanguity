"""claims_csv: a name, its arguments as a JSON list, then what 0.4.2's claims spreadsheet importer gives, every file
made up.

  csv     [insurer name or null, mapping or null, dates or null, preferred order or null, {file: text, or
          {"hex": its bytes}}]: detect's
          score, the files reads names, and the parse: the data as json.dumps writes it, the warnings [kind, text, file],
          the files taken and the date questions; or the refusal's words; or "crash" where Python fails with no words
          of its own
  field   [header]: the column claims_csv._field reads it as, or null"""
import json, os, random, sys, tempfile

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HEAD = "Date of service,Provider,Description,Code,Billed,Plan paid,You owe,Status,Claim number\n"
PLAIN = "Date of service,Provider,Billed,Plan paid,You owe\n"
MF, DF = "month first", "day first"


def row(*cells):
    return ",".join(cells) + "\n"


def visit(day="2026-03-14", owe="12.35", status="Processed", claim="EX-1001", billed="142.00", paid="61.18",
          provider="Valley Lab", desc="Office visit", code="99214"):
    return row(day, provider, desc, code, billed, paid, owe, status, claim)


def hand():
    """[(insurer, mapping, dates, prefer, {file: text})] written out: each holds one rule"""
    one = lambda text, insurer=None, mapping=None, dates=None, prefer=None: (insurer, mapping, dates, prefer, {"eob.csv": text})
    two = lambda a, b: (None, None, None, None, {"old.csv": a, "new.csv": b})
    out = []
    copays = "".join(visit(f"2026-01-{i + 1:02d}", "25.00", claim=f"CP-{i}") for i in range(20))
    refund = visit("2026-02-01", "-25.00", claim="CP-R", billed="-142.00", paid="-61.18")
    out.append(one(HEAD + copays + refund))
    out.append(one(HEAD + copays + visit("2026-01-03", "-25.00", claim="CP-2", billed="-142.00", paid="-61.18")))
    # voided, pending, resent, and taken back in a negative row
    for claim in ("EX-1", ""):
        a = visit(claim=claim, status="Processed")
        v = visit(claim=claim, status="Voided")
        p = visit(claim=claim, status="Pending", owe="0")
        back = visit(claim=claim, status="Reversal", owe="-12.35", billed="-142.00", paid="-61.18")
        for text in (a + v, v + a, v, p + a, a + p, p, p + v, v + back + a, a + back, v + back):
            out.append(one(HEAD + text))
        for x, y in ((a, v), (v, a), (a, p), (p, a), (v, v), (a, a)):
            out.append(two(HEAD + x, HEAD + y))
        out.append(two(HEAD + a + v, HEAD + v))
        out.append(two(HEAD + v + a, HEAD + v))
    a, changed = visit(claim="EX-1"), visit(claim="EX-1", owe="10.00")
    later = visit("2026-04-01", claim="EX-9")
    out.append(two(HEAD + a, HEAD + changed))
    out.append(two(HEAD + a + later, HEAD + changed))
    out.append(two(HEAD + a, HEAD + changed + later))
    out.append(two(HEAD + changed + later, HEAD + a))
    out.append(two(HEAD + a + a, HEAD + a))
    out.append(two(HEAD + a, HEAD + visit(claim="EX-1", desc="Injection", billed="50")))
    # of two files that tie but in one text, the greater row
    out.append(two(HEAD + visit(claim="T", status="Processed"), HEAD + visit(claim="T", status="Paid")))
    out.append(two(HEAD + visit(claim="T", status="Paid"), HEAD + visit(claim="T", status="Processed")))
    for x, y in (("Alpha", "Beta"), ("Beta", "Alpha"), ("o'Hara", "Zed"), ("\u00e9", "z")):
        out.append(two(HEAD + visit(claim="T", provider=x), HEAD + visit(claim="T", provider=y)))
    # a claim's lines added up, its status and first and last day
    lines = (visit("2026-03-05", claim="L", desc="Draw", code="36415", billed="10.10", paid="5.05", owe="0.10")
             + visit("2026-03-02", claim="L", desc="Panel", code="80053", billed="20.20", paid="10.10", owe="0.20")
             + visit("2026-03-09", claim="L", desc="X" * 150, code="", billed="0.40", paid="0", owe="0", status="Denied"))
    out.append(one(HEAD + lines))
    out.append(one(HEAD + visit(claim="S", status="Voided", owe="1") + visit(claim="S", status="", desc="b")
                   + visit(claim="S", status="Paid", desc="c")))
    out.append(one(HEAD + visit(claim="S", status="Reversal", owe="-1", desc="a") + visit(claim="S", status="Denied", desc="b")))
    # keys without a claim number
    nameless = visit(claim="", provider=" Dr. A ", desc="VISIT")
    out.append(one(HEAD + nameless + nameless))
    out.append(one(HEAD + visit(claim="", status="Voided")))
    out.append(one(HEAD + visit(claim="X") + visit(claim="X", day="2026-03-15")))
    # the same claim number of two insurers
    with_insurer = "Date of service,Provider,Billed,Plan paid,You owe,Claim number,Insurer\n"
    out.append(one(with_insurer + "2026-01-02,Lab,1,1,1,A,One\n2026-01-02,Lab,2,1,1,A,Two\n2026-01-02,Lab,3,1,1,A,\n"))
    out.append(one(HEAD + visit(), insurer="Northfield Health"))
    out.append(one(HEAD + visit(), insurer=""))
    # amounts: decimal commas, thousands, the reading of releases up to 0.4.0, the deductible
    semi = "Date of service;Provider;Billed;Plan paid;You owe;Deductible;Claim number\n"
    out.append(one(semi + "2026-01-02;Lab;1.250;1,50;(2,00);1.250;\n2026-01-03;Lab;\u20ac 12.345.678;12.50;0.250;;C\n"))
    out.append(one(semi + "2026-01-02;Lab;1.250;1.50;2.00;1.250;C\n"))
    out.append(one(semi + "2026-01-02;Lab;1,50;1.50;1.250;;C\n"))
    out.append(one(semi + "2026-01-02;Lab;1.250;1,50;2;1,50;C\n2026-01-02;Lab;2.250;1,50;2;;C\n"))
    ded = "Date of service,Provider,Billed,Plan paid,You owe,Deductible,Claim number,Status\n"
    out.append(one(ded + "2026-01-02,Lab,10,1,1,0.10,D,\n2026-01-02,Lab,10,1,1,0.20,D,\n2026-01-02,Lab,10,1,1,,D,\n"))
    out.append(one(ded + "2026-01-02,Lab,10,1,1,,E,\n2026-01-03,Lab,10,1,1,0,F,\n2026-01-04,Lab,10,1,1,5,G,Voided\n"
                         "2026-01-05,Lab,10,1,1,,H,Voided\n2026-01-06,Lab,10,1,1,n/a,I,\n"))
    for bad in ("abc", "1.2.3", "1e13", "1000000000001", "-1000000000001", "1000000000000", "$1,250.00", "($5.00)",
                "USD 5", "5 usd", "-", "n/a", "N/A", "\u2014", "", "--5", "+5", "-0", "(0)", "\u0661,\u0662\u0663"):
        for at in range(4):
            cells = ["1", "1", "1", "1"]
            cells[at] = f'"{bad}"'
            out.append(one(ded + "2026-01-02,Lab," + ",".join(cells) + ",Z,\n2026-01-03,Lab,1,1,1,,Y,\n"))
    # dates
    for written in ("3/11/2026|04/05/2026", "3/11/2026|14/3/2026", "14/3/2026|3/14/2026|5/6/2026", "03-11-2026",
                    "06.07.2026", "3/11/2026|04-05-2026|06.07.2026|7-8-2026|2026-01-02", "2026-03-11", "3/3/2026",
                    "0/5/2026|3/11/2026", "0/5/2026|2026-03-11", "2026-02-30|January 5, 2026|5 Jan 2026|20260105",
                    "not a date|\u00a0|2026-13-01"):
        text = PLAIN + "".join(row(f'"{d}"', "Lab", str(40 + i), "1.00", "1.00") for i, d in enumerate(written.split("|")))
        out.append(one(text))
        for sep in "/-.":
            if sep in written:
                for prefer in (MF, DF):
                    out.append(one(text, prefer=prefer))
                    out.append(one(text, dates={"eob.csv": {sep: prefer}}, prefer=MF if prefer == DF else DF))
    ends = "Date of service,End date,Provider,Billed,Plan paid,You owe,Claim number\n"
    out.append(one(ends + "2026-01-02,3/4/2026,Lab,10,1,1,\n5/6/2026,7/8/2026,Lab,11,1,1,\n"))
    out.append(one(ends + "2026-01-02,2026-01-09,Lab,10,1,1,A\n2026-01-05,bad,Lab,10,1,1,A\n2026-01-07,,Lab,10,1,1,A\n"))
    out.append(one(ends + "2026-01-09,2026-01-02,Lab,10,1,1,B\n"))
    out.append(one(ends + "2026-01-02T10:00:00Z,,Lab,10,1,1,B\n2026-01-02,,Lab,10,1,1,B\n"))
    out.append((None, None, {"b.csv": {"/": DF}}, None, {"a.csv": PLAIN + "3/11/2026,Lab,1,1,1\n", "b.csv": PLAIN + "5/6/2026,Lab,1,1,1\n"}))
    # pharmacy rows and drug names
    kinds = "Date of service,Pharmacy,Drug,Type,Billed,Plan paid,You owe,Status,Claim number\n"
    for kind in ("Pharmacy", "RX", "Rx claim", "rxa", "Drug", "Prescription", "PRE\u017fCRIPTION", "prescr\u0130pt\u0131on", "Medical", "", "pharm", "Dr ug"):
        for drug in ("ONDANSETRON TAB 8MG", "Ondansetron tab", "", "INSULIN GLARGINE PEN", "123"):
            out.append(one(kinds + row("2026-01-02", "CORNER DRUG", drug, kind, "5", "4", "1", "Paid", "R")))
    out.append(one(kinds + row("2026-01-02", "", "", "rx", "5", "4", "1", "Rejected", "R")))
    out.append(one(kinds + row("2026-01-02", "P", "A", "medical", "5", "4", "1", "not covered", "R")
                   + row("2026-01-03", "Q", "B", "rx", "5", "4", "1", "", "R")))
    # mappings
    odd = "When,Who,Charged,Covered,Mine\n2026-01-02,Lab,3,2,1\n"
    by_name = {"date": "When", "provider": "Who", "billed": "Charged", "paid": "Covered", "owe": "Mine"}
    for mapping in (by_name, {"date": 0, "provider": 1, "billed": 2, "paid": 3, "owe": 4}, {"date": "Nope"},
                    {"date": " when ", "provider": "WHO!", "billed": "charged", "paid": "covered", "owe": "mine"},
                    {**by_name, "desc": "", "code": None, "nonsense": "Who"}, {**by_name, "claim": 9}, {"owe": 5},
                    {"provider": "x'y"}, {}, {**by_name, "billed": 4}):
        out.append(one(odd, mapping=mapping))
    out.append(one(HEAD + visit(), mapping={"owe": "Billed"}))
    # headers: preamble, delimiters, the best row
    out.append(one("Claims export\n\n" + HEAD + visit()))
    out.append(one("date,billed,paid\n" + HEAD + visit()))
    out.append(one("date,billed,paid,you owe\n1,2\n"))
    out.append(one("date,amount billed,amount paid,you owe,claim,status,code,type,insurer,service,end date\n"))
    out.append(one("x\n" * 10 + HEAD + visit()))
    out.append(one("x\n" * 9 + HEAD + visit()))
    for d in (";", "\t"):
        out.append(one((HEAD + visit(provider='"A, B; C"')).replace(",", d).replace(f'"A{d} B; C"', '"A, B; C"')))
    out.append(one('Date of service,"Provider, name",Billed,Plan paid,You owe\n2026-01-02,Lab,1,1,1\n'))
    out.append(one('Date of service,Provider,Billed,Plan paid,"You owe\n2026-01-02,Lab,1,1,1\n'))
    out.append(one(PLAIN + '2026-01-02,"Lab\n line two",1,1,1\n2026-01-03,"open,1,1,1\n2026-01-04,Lab,1,1,1\n'))
    out.append(one(PLAIN + "2026-01-02," + "a" * 131073 + ",1,1,1\n"))
    out.append(one("a" * 131073 + "," + PLAIN))
    out.append(one((PLAIN + "2026-01-02,Lab,1,1,1\n").replace("\n", "\r\n")))
    out.append(one("\ufeff" + PLAIN + "2026-01-02,Lab,1,1,1\n"))
    # columns not read
    more = "".join(f",Extra  {i} {'n' * (70 if i == 0 else 0)}" for i in range(15))
    out.append(one(PLAIN.strip() + more + ",Empty,,Currency\n2026-01-02,Lab,1,1,1" + ",v" * 15 + ", ,unnamed,eur\n"))
    out.append(one(PLAIN.strip() + ",Member\n2026-01-02,Lab,1,1,1,Sam\n"))
    out.append(one(PLAIN.strip() + ",Member,Group\n2026-01-02,Lab,1,1,1\n,,,,,,x\n"))
    # currencies
    for cell in ("EUR", "\u20ac", "usd", "Euro", "Not set", "", "US$", "ZZZ"):
        out.append(one(PLAIN.strip() + ",Currency\n2026-01-02,Lab,\u00a31,1,1," + cell + "\n"))
    out.append(one(PLAIN + "2026-01-02,Lab,\u20ac1,1 GBP,1\n2026-01-03,Lab,US$1,1,1\n"))
    out.append(one(PLAIN.strip() + ",Deductible\n2026-01-02,Lab,1,1,1,\u00a55\n"))
    # rows said, and refusals
    bad = "".join(row("", "Lab", "1", "1", "1") + row("nope", "Lab", "1", "1", "1") for _ in range(7))
    out.append(one(PLAIN + bad + "2026-01-02,Lab,1,1,1\n"))
    out.append(one(PLAIN + bad))
    out.append(one(PLAIN))
    out.append(one(""))
    out.append(one("\n\n \n"))
    out.append(one("Claim,Note\n1,made up\n"))
    out.append(one("Date,Claim,  Note  \n1,made up,x\n"))
    out.append(one(",,\n"))
    out.append((None, None, None, None, {}))
    out.append((None, None, None, None, {"a.json": "{}"}))
    good = HEAD + visit()
    out.append((None, None, None, None, {"b.csv": "x,y\n", "a.csv": good}))
    out.append((None, None, None, None, {"b.csv": "x,y\n", "a.csv": "", "c.TXT": "p\n"}))
    out.append((None, None, None, None, {"b.tsv": good.replace(",", "\t"), "sub/a.csv": visit()}))
    out.append((None, None, None, None, {"z.csv": good, "a.csv": HEAD + visit(claim="Q", day="3/4/2026")}))
    # a voided row without a number corrects nothing an earlier release read
    out.append(one(semi + "2026-01-02;Lab;1.250;1,50;2,00;;\n", mapping={"status": "Claim number"}))
    stated = semi.replace("\n", ";Status\n")
    out.append(one(stated + "2026-01-02;Lab;1.250;1,50;2,00;;;Voided\n"))
    out.append(one(semi + "2026-01-02;Lab;,50;1.250;2;;C\n"))
    for n in (69, 70, 71, 139, 140, 141):
        out.append(one(HEAD + visit(claim="L", desc="d" * n)))
    # rows without a number that are alike: a zero written "-0" is a zero, and another share is another row
    for billed, paid in (("(0)", "5"), ("0", "6"), ("0", "5")):
        live = visit(claim="", billed="0", paid="5", owe="1")
        other = visit(claim="", provider="Zed", billed="7")
        out.append(one(HEAD + live + other + visit(claim="", billed=billed, paid=paid, owe="1", status="Voided")))
    out.append(two(HEAD + visit(claim="T", provider="A", desc="visit"), HEAD + visit(claim="T", provider="B", desc="Visit")))
    # which row names the columns
    out.append(one("date,billed,paid\ndate,billed,you owe\n1,2,3\n"))
    out.append(one("status,claim,type,code\ndate,billed\n1,2\n"))
    out.append(one(PLAIN + PLAIN.strip() + ",Status,Code\n2026-01-02,Lab,1,1,1\n"))
    out.append(one("Date of service,Provider,Billed,Billed Amount,Plan paid,You owe\n2026-01-02,Lab,1,2,3,4\n"))
    out.append(one("date,paid,you owe\n1,2,3\n"))
    out.append(one("date,provider,Who!,Who,Plan paid,You owe,Billed\n2026-01-02,a,b,c,1,1,1\n", mapping={"provider": "Who"}))
    out.append(one("date,Who!,Who,Plan paid,You owe,Billed\n2026-01-02,b,c,1,1,1\n", mapping={"provider": "Who"}))
    for kind in ("xrx", "brx claim", "rx2", "2rx", "rx-claim", "a rx", "_rx"):
        out.append(one(kinds + row("2026-01-02", "P", "Drug", kind, "5", "4", "1", "Paid", "R")))
    out.append(one(PLAIN + '2026-01-02,Lab,1,1,1\n2026-01-03,' + "a" * 131073 + ",1,1,1\n"))
    out.append(one("note\n" + PLAIN + "2026-01-02,Lab,1,1,1\nx,Lab,1,1,1\n"))
    out.append(one(PLAIN + "2026-01-02,Lab,1,1,1\n", mapping={"owe": 5}))
    # rows without a number, voided and pending with the same amounts: sent again, so the pending one is what counts
    voided_, pending = (visit(claim="", billed="10", paid="4", owe="6", status=s) for s in ("Voided", "Pending"))
    out.append(one(HEAD + voided_ + pending))
    out.append(one(HEAD + pending + voided_))
    out.append(two(HEAD + voided_, HEAD + pending))
    # bytes that aren't UTF-8: UTF-16 either way round, Windows-1252, and what is marked as UTF-16 and isn't
    text = PLAIN + "2026-01-02,Dr. Ren\u00e9e \u20ac,1,1,1\n"
    good = (PLAIN + "2026-01-03,Lab,2,2,2\n").encode()
    broken = [b"\xff\xfe" + text.encode("utf-16-le")[:-1], b"\xff\xfea\x00\x00\xd8", b"\xfe\xff\xdc\x00\x00a"]
    for raw in [text.encode("utf-16"), b"\xfe\xff" + text.encode("utf-16-be"), text.encode("cp1252"),
                text.encode("utf-8-sig"), text.encode("cp1252") + b"\x81\x8d\x00\n"] + broken:
        out.append((None, None, None, None, {"eob.csv": {"hex": raw.hex()}}))
        out.append((None, None, None, None, {"a.csv": {"hex": raw.hex()}, "b.csv": {"hex": good.hex()}}))
    return out


HEADERS = ["Billed Amt", "Total Plan Paid", "$ You Owe", "You Owe ($)", "Amount Billed [USD]", "Value (x)", "Amount",
           "Total", "Amt Paid", "Billed  total  amount", "DATE OF SERVICE", "Date(s) of Service", "Claim #", "x" * 201,
           "Provider (" + "y" * 200 + ")", "Paid$Amount", "total owed", "totals billed", "billedamt", "", "\u212aind",
           "Doctor/Facility", "CPT/HCPCS Code"]

DATES = ["2026-01-05", "2026-01-05", "2026-01-05", "2026-01-06", "2026-02-10", "1/5/2026", "05/01/2026", "13/1/2026",
         "1-5-2026", "5.1.2026", "Jan 5, 2026", "2026-01-05T08:30:00-06:00"]
ODD_DATES = ["", "2026-02-30", "January", "  ", "0/0/2026"]
AMOUNTS = ["0", "10", "10.00", "25.50", "100.25", "1234.567", "-10", "-25.50", "$1,250.00", "($5.00)", "12,50", "0.10",
           "0.20", "2.675", "1.250", "-0", ""]
ODD_AMOUNTS = ["abc", "1,2,3", "1e13", "-", "n/a", "$", "EUR 4", "1.250,00", "12.345.678"]
STATUSES = ["Processed", "Processed", "Processed", "Paid", "", "Denied", "Voided", "Cancelled", "Pending", "In Process",
            "Rejected", "Adjusted", "Reversed", "Claim denied"]


def made(chance):
    """A made upload of one to three spreadsheets that share claims"""
    columns = ["Date of service", "Provider", "Billed", "Plan paid", "You owe"]
    extras = ["Status", "Claim number", "Description", "Code", "Claim type", "Insurer", "To date", "Deductible",
              "Currency", "Member"]
    decimal = chance.random() < 0.15
    odd = chance.choice([0.0, 0.02, 0.15])

    def pick(usual, strange):
        return chance.choice(strange if chance.random() < odd else usual)

    def amount():
        x = pick(AMOUNTS, ODD_AMOUNTS)
        return x.translate(str.maketrans(",.", ".,")) if decimal else x

    def cell(name):
        if name in ("Date of service", "To date"):
            return pick(DATES, ODD_DATES)
        if name in ("Billed", "Plan paid", "You owe", "Deductible"):
            return amount()
        return chance.choice({
            "Provider": ["Valley Lab", "CORNER PHARMACY", "dr. o'hara", "", "Lab"],
            "Status": STATUSES, "Claim number": ["A", "B", "C", "", ""],
            "Description": ["Office visit", "office  visit", "ONDANSETRON TAB 8MG", "Room and board", "CT chest", ""],
            "Code": ["99213", "00120", "00305", "J1885", ""], "Claim type": ["Medical", "Medical", "Pharmacy", "rx", ""],
            "Insurer": ["", "", "", "One"], "Currency": ["", "USD", "EUR", "Euro"], "Member": ["", "Sam"]}[name])

    pool_columns = columns + chance.sample(extras, chance.randrange(len(extras) + 1))
    pool = [{name: cell(name) for name in pool_columns} for _ in range(chance.choice([1, 2, 3, 4, 6, 9]))]
    files = {}
    for rel in chance.sample(["a.csv", "b.csv", "c.csv"], chance.choice([1, 1, 2, 3])):
        head = list(pool_columns)
        if chance.random() < 0.3:
            chance.shuffle(head)
        d = chance.choice([",", ",", ";", "\t"])
        written = lambda c: '"' + c.replace('"', '""') + '"' if d in c or '"' in c else c   # noqa: E731
        rows = []
        for base in chance.sample(pool, chance.randrange(1, len(pool) + 1)):
            r = dict(base)
            if chance.random() < 0.3:
                for name in chance.sample(head, 1):
                    r[name] = cell(name)
            if chance.random() < 0.2 and "Status" in r:
                r["Status"] = chance.choice(["Voided", "Pending", "Paid"])
            rows.append(d.join(written(r[name]) for name in head))
            if chance.random() < 0.1:
                rows.append(rows[-1] if chance.random() < 0.7 else "")
        files[rel] = "\n".join([d.join(head)] + rows) + "\n"
    insurer = chance.choice([None, None, None, "Northfield Health"])
    prefer = chance.choice([None, None, MF, DF])
    dates = {rel: {chance.choice("/-."): chance.choice([MF, DF])} for rel in files} if chance.random() < 0.2 else None
    return insurer, None, dates, prefer, files


def kind_of(w, common):
    if isinstance(w, common.NotRead):
        return ["notread", str(w), w.file]
    return ["check" if isinstance(w, common.Check) else "plain", str(w)]


def parsed(module, common, insurer, mapping, dates, prefer, files):
    """What the importer says of an upload"""
    with tempfile.TemporaryDirectory() as work:
        paths = {}
        for rel, text in files.items():
            paths[rel] = os.path.join(work, rel)
            os.makedirs(os.path.dirname(paths[rel]), exist_ok=True)
            with open(paths[rel], "wb") as f:   # bytes that are no UTF-8 are written as {"hex": ...}
                f.write(bytes.fromhex(text["hex"]) if isinstance(text, dict) else text.encode("utf-8"))
        try:
            score = module.detect(paths)
        except Exception:   # weakened: as importers.scores has a detect that fails
            score = 0.0
        try:
            reads = sorted(module.reads(paths))
        except Exception:   # weakened: recorded as that
            reads = "crash"
        try:
            with common.reading_heard() as reading:
                out = module.parse(paths, mapping, insurer, dates, prefer)
            said = {"data": json.dumps(out["data"], separators=(",", ":")),
                    "warnings": [kind_of(w, common) for w in out["warnings"]], "took": sorted(reading.read)}
            if "dates" in out:
                said["dates"] = json.dumps(out["dates"], separators=(",", ":"))
        except ValueError as e:
            said = {"refused": str(e).replace(work + os.sep, "")}
        except Exception:   # weakened: what Python fails on with no words is recorded as that
            said = "crash"
        return [score, reads, said]


def line(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import claims_csv, common
    chance = random.Random("claims-csv")
    with open(os.path.join(ROOT, "tests", "fixtures", "importers", "claims-csv", "eob", "claims.csv"),
              encoding="utf-8") as f:
        fixture = (None, None, None, None, {"claims.csv": f.read()})
    out = [line("csv", list(case), parsed(claims_csv, common, *case))
           for case in [fixture] + hand() + [made(chance) for _ in range(320)]]
    headers = [s for spellings in claims_csv.FIELDS.values() for s in spellings] + HEADERS
    for header in headers + [h.upper() + " (USD)" for h in headers[::7]]:
        out.append(line("field", [header], claims_csv._field(header)))
    return out
