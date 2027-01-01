"""payments_firefly: a name, its arguments as a JSON list, then what 0.4.2's Firefly III payments importer gives,
every file made up.

  ff      [choice or null, {file: text, or {"hex": its bytes}}]: detect's score and the parse: the data, choices and
          choice as json.dumps writes them, the warnings [kind, text, file] and the files taken; or the refusal's
          words; or "crash" where Python fails with no words of its own
  kinds   []: _payments.KINDS["firefly"], what the settings page names of this kind of file"""
import csv, io, json, os, random, sys, tempfile

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-firefly")

# the header rows Firefly III 6.2 and 6.1 write
V62 = ("user_id,group_id,journal_id,created_at,updated_at,group_title,type,currency_code,amount,foreign_currency_code,"
       "foreign_amount,primary_currency_code,pc_amount,pc_foreign_amount,description,date,source_name,source_iban,"
       "source_type,destination_name,destination_iban,destination_type,reconciled,category,budget,bill,tags,notes")
V61 = ("user_id,group_id,journal_id,type,amount,foreign_amount,currency_code,foreign_currency_code,description,date,"
       "source_name,source_iban,source_type,destination_name,destination_iban,destination_type,reconciled,category,"
       "budget,bill,tags,notes")
NEEDED = ("journal_id", "group_id", "type", "amount", "date", "description", "source_name", "destination_name",
          "category", "tags")

MINE = {"categories": ["Dental", "Medical", "Pharmacy"], "tags": [], "budgets": [], "deposits": True}


def sheet(rows, header=V62, end="\r\n"):
    """A Firefly III export of these rows ({column: cell}), each one cell shorter than the header, as Firefly writes"""
    names = header.split(",")
    out = io.StringIO()
    w = csv.writer(out, lineterminator=end)
    w.writerow(names)
    for r in rows:
        w.writerow([r.get(h.strip().lower(), "") for h in names][:-1])
    return out.getvalue()


def row(j, kind="Withdrawal", amount="-40.00", day="2026-03-02", **kw):
    return {"group_id": str(j), "journal_id": str(j), "type": kind, "currency_code": "USD", "amount": amount,
            "description": "Visit", "date": day + "T00:00:00-05:00" if day else "", "source_name": "Checking (fictional)",
            "destination_name": "Lakeside Clinic (fictional)", "category": "Medical", "budget": "Health", "tags": "HSA", **kw}


def case(files, choose=None):
    return [choose, files]


def one(rows, choose=MINE, **kw):
    return case({"ff.csv": sheet(rows, **kw)}, choose)


def both(rows, choose=MINE, **kw):
    """A first read and one with a choice"""
    return [one(rows, None, **kw), one(rows, choose, **kw)]


def fixtures():
    out = []
    for version in ("v6-1", "v6-2"):
        with open(os.path.join(FIXTURES, version, "firefly-export.csv"), "rb") as f:
            files = {"firefly-export.csv": {"hex": f.read().hex()}}
        for choose in (None, MINE, {**MINE, "deposits": False}, {**MINE, "categories": [], "tags": ["HSA"]},
                       {**MINE, "categories": [], "budgets": ["Health"]}, {**MINE, "categories": ["Rent", "Income"]},
                       {}, {"categories": [], "tags": [], "budgets": [], "deposits": True}):
            out.append(case(files, choose))
    return out


def amounts():
    texts = ["-2.675", "-0.1", "+19.999999999999", "-0.001", "0.004", "-0.005", "0.015", "0.025", "1.005", "-1000000000000.01",
             "-1000000000000.00", "1000000000000.004", "1000000000000.005", "9999999999999.999999999999",
             "10000000000000", "1.0000000000001", "1e5", "12,50", "1,250.00", "$5", ".5", "5.", "--5", "+-5", " -7.50 ",
             "007", "0", "-0", "0.00", "", "   ", "NaN", "Infinity", "\u0664\u0660", "1 000", "5\n", "123456789.125"]
    out = [x for t in texts for x in both([row(1, amount=t), row(2, "Deposit", amount=t)])]
    out += both([row(i, amount=a) for i, a in enumerate(("-3", "-2", "-1", "-2.00", "5", "0.01"), 1)])
    return out


def days():
    texts = ["2026-02-30", "2026-13-01", "20260302", "2026-0302", "03/02/2026", "", "   ", "abc", "\u0662\u0660\u0662\u0666-03-02",
             "2026-03-02", "  2026-03-02  ", "2026-03-02T99:99:99", "0000-01-01", "9999-12-31", "2026-2-3"]
    out = []
    for t in texts:
        out += both([row(1, day="", date=t), row(2)])
    out += both([row(1, day="", date="2026-02-30"), row(2, day="", date="2025-02-29"), row(3, amount="x"),
                 row(4, currency_code="EUR")])
    out.append(one([row(1, day="", date="2026-02-30")]))
    return out


def kinds_and_currencies():
    out = []
    for kind in ("Withdrawal", "withdrawal", " WITHDRAWAL ", "Deposit", "Transfer", "Opening balance", "Opening  Balance",
                 "opening\u00a0balance", "Reconciliation", "Liability credit", "Invalid", "", "withdrawals"):
        out += both([row(1, kind), row(2)])
    out += both([row(1, currency_code="EUR"), row(2, currency_code="USD"), row(3, currency_code="")])
    out += both([row(1, currency_code="eur"), row(2, currency_code=" EUR "), row(3, currency_code="USD")])
    out += both([row(1, currency_code="EURO"), row(2, currency_code="EURO"), row(3, currency_code="USD")])
    out += both([row(1, currency_code=""), row(2, currency_code="")])
    out += both([row(1, currency_code="\u00a3"), row(2, currency_code="")])
    out += both([row(1, currency_code="JPY", amount="x"), row(2, currency_code="JPY", day=""), row(3, currency_code="USD")])
    # a row left out for itself is counted under one reason only
    out += both([row(1, "Transfer", currency_code="EUR"), row(1, "Transfer"), row(2, "Invalid"), row(2, "Invalid"),
                 row(3, currency_code="EUR"), row(3, currency_code="EUR"), row(4), row(5), row(6)])
    return out


def names_and_choosing():
    out = []
    rows = [row(1, category="Medical\u202e", tags="a, b ,a,,"), row(2, category=" Medical\u200b ", tags=""),
            row(3, category="", tags="HSA\x00,", budget=""), row(4, category="c" * 119 + " d", tags="t" * 130),
            row(5, category="Dental  care", tags="\u00a0x\u00a0,x"), row(6, "Deposit", category="Income", tags="pay")]
    long_name = "c" * 119
    for choose in (None, MINE, {**MINE, "tags": ["HSA"]}, {**MINE, "tags": ["b", "x"], "categories": []},
                   {**MINE, "categories": [long_name, long_name + " "]}, {**MINE, "categories": [""], "budgets": [""]},
                   {**MINE, "categories": [], "tags": [""]}, {"categories": "Medical", "tags": {"a": 1}, "deposits": 1},
                   {"tags": ["pay"]}, {"tags": ["pay"], "deposits": ""}, {"tags": ["pay"], "deposits": "no"},
                   {"categories": [1, None, ["Medical"]]}, {"words": ["lakeside"]}):
        out.append(one(rows, choose))
    out += both([row(i, category=f"Kind {i % 7}", tags=f"t{i % 5},u{i % 3}", budget=f"b{i}") for i in range(1, 40)])
    out += both([row(i, category=f"n{i:04d}", tags="", budget="") for i in range(1, 520)],
                {**MINE, "categories": ["n0001", "n0519"]})
    return out


def texts():
    out = []
    long = "LAKESIDE CLINIC ACCT 4111111111111111"
    out += both([row(1, destination_name=long, description="ref 000099990921", source_name="Checking 000123454471"), row(2)])
    out += both([row(1, "Deposit", source_name=long, destination_name="Card 4111-1111", description="12345678901")])
    for payee in ("", "   ", "\u200b", "  padded  ", "x" * 300, "\u202eClinic\x00 A", "ACH 1 2 3 4 5 6 7 8 9"):
        out += both([row(1, destination_name=payee, description="Memo text 123456789"),
                     row(2, "Deposit", source_name=payee, description="")])
    out += both([row(1, description="m" * 600, source_name="a" * 200, category="p" * 150 + " premium")])
    for category, memo, payee in (("Dental insurance premiums", "", "A"), ("", "rx", "A"), ("", "", "Vision Center"),
                                  ("Pharmacy", "dentist", "A"), ("PHARMACY", "", "A"), ("Food", "", "Corner Pharmacy"),
                                  ("", "device", "A"), ("Insurance Premium" + "x" * 130, "", "A")):
        out.append(one([row(1, category=category, description=memo, destination_name=payee)],
                       {"categories": [category[:120]], "deposits": True, "tags": ["HSA"]}))
    return out


def order_and_keys():
    rows = [row(3, destination_name="b", amount="-2"), row(1, destination_name="B", amount="-1"),
            row(2, destination_name="a", amount="-9", day="2026-03-03"), row(4, destination_name="\u00c4", amount="-1"),
            row(5, "Deposit", source_name="b", amount="3")]
    out = both(rows)
    # one journal twice; another day, another key; ids that differ in case or space only
    out += both([row(17), row(17), row(17, day="2026-03-09"), row(18, group_id="AB", journal_id=" 1 "),
                 row(19, group_id=" ab ", journal_id="1"), row(20, group_id="", journal_id=""), row(21, group_id="", journal_id="")])
    # the first of two is a transfer, or in another currency: the second is still listed twice
    out += both([row(1, "Transfer"), row(1), row(2, currency_code="EUR"), row(2), row(3), row(4)])
    out.append(case({"b.csv": sheet([row(17), row(30)]), "a.csv": sheet([row(17)])}, MINE))
    out.append(case({"b.csv": sheet([row(1, currency_code="EUR"), row(2, currency_code="EUR"), row(3, currency_code="USD")]),
                     "a.csv": sheet([row(4, currency_code="USD")])}, MINE))
    return out


def files_and_headers():
    out = []
    plain = sheet([row(1)])
    good = {"ff.csv": plain}
    for other in ({"notes.csv": "Date,Payee,Amount\n2026-01-01,A,1\n"}, {"b.pdf": "%PDF"}, {"x/y.txt": ""},
                  {"a.csv": "", "z.csv": "\n" + plain}):
        out.append(case({**good, **other}, MINE))
        out.append(case(other, None))
    out.append(case({}, None))
    for name in ("FF.CSV", "ff.tsv", "ff.txt", "ff.csv.bak", "ff"):
        out.append(case({name: plain}, None))
    for missing in NEEDED:
        header = ",".join(h for h in V62.split(",") if h != missing)
        out.append(case({"ff.csv": sheet([row(1)], header)}, MINE))
    out.append(one([row(1)], header=",".join(" " + h.upper() + " " for h in V62.split(","))))
    out.append(one([row(1)], header=",".join(NEEDED)))
    out.append(one([row(1)], header=",".join(reversed(NEEDED))))
    out.append(one([row(1)], header=V61))
    out.append(one([row(1, category="Rent")], header="category," + V62))   # the first of two columns of one name
    out.append(case({"ff.csv": ",".join(NEEDED) + "\n"}, MINE))
    out.append(case({"ff.csv": ",".join(NEEDED) + "\n\n , ,\n9,1,Withdrawal,-5,2026-03-02,V,C,P,Medical,HSA\n\n"}, MINE))
    # short rows, long rows, a quoted cell over two lines, and warnings that count lines
    out.append(case({"ff.csv": ",".join(NEEDED) + '\n1,1,Withdrawal\n2,2,Withdrawal,-5,2026-03-02,"two\nlines",C,P,Medical,HSA\n'
                     '3,3,Withdrawal,x,2026-03-02,V,C,P,Medical,HSA,more,and more\n'}, MINE))
    out.append(case({"ff.csv": ",".join(NEEDED) + "\n" + "".join(f"{i},{i},Withdrawal,x,2026-03-02,V,C,P,M,\n" for i in range(9))}, None))
    # a header whose first line ends inside quotes
    out.append(case({"ff.csv": ",".join(NEEDED) + ',"notes\nmore"\n1,1,Withdrawal,-5,2026-03-02,V,C,P,Medical,HSA,n\n'}, MINE))
    # bytes: UTF-8 with a mark, UTF-16, Windows-1252, carriage returns alone, a broken UTF-16
    out.append(case({"ff.csv": {"hex": plain.encode("utf-8-sig").hex()}}, MINE))
    out.append(case({"ff.csv": {"hex": plain.encode("utf-16").hex()}}, MINE))
    out.append(case({"ff.csv": {"hex": sheet([row(1, destination_name="Caf\u00e9")]).encode("cp1252").hex()}}, MINE))
    out.append(case({"ff.csv": sheet([row(1), row(2)], end="\r")}, MINE))
    out.append(case({"ff.csv": {"hex": (plain.encode("utf-16") + b"x").hex()}}, MINE))
    out.append(case({"ff.csv": {"hex": (plain.encode("utf-16") + b"x").hex()}, "a.csv": plain}, MINE))
    # a header past what is read to recognise a file
    out.append(case({"ff.csv": ",".join(NEEDED) + "," + "x" * 17000 + "\n1,1,Withdrawal,-5,2026-03-02,V,C,P,M,\n"}, MINE))
    # cells past the reader's limit, in a row and in a header
    out.append(case({"ff.csv": sheet([row(1), row(2, description="x" * 131_073)])}, MINE))
    out.append(case({"a.csv": plain, "ff.csv": ",".join(NEEDED) + ',"' + "x" * 140_000 + '"\n'}, MINE))
    out.append(case({"ff.csv": ",".join(NEEDED) + ',\n1,"open'}, MINE))
    return out


def made(chance):
    """An upload of made rows of any of the values each column is read by"""
    words = ["", "Medical", "Dental", "Pharmacy", "Rent", "a,b", "HSA", " x ", "rx", "123456789012", "\u202eq", "\u00e9",
             "99990921 11", "premium", "vision", "\"q\"", "l\nl"]
    values = {"type": ["Withdrawal", "Deposit", "Transfer", "Opening balance", "Reconciliation", "Other", "", "DEPOSIT"],
              "amount": ["-40.00", "40", "-0.005", "0", "x", "", "1e3", "+12.345", "-1000000000001"],
              "currency_code": ["", "USD", "usd", "EUR", "GBP", "EURO"],
              "date": ["2026-03-02T00:00:00-05:00", "2026-01-09", "20260110", "2026-02-30", "", "x", "2025-12-31"],
              "group_id": ["1", "2", "3"], "journal_id": ["1", "2", "3", "4"]}
    for column in ("description", "source_name", "destination_name", "category", "budget", "tags"):
        values[column] = words

    def upload():
        header = chance.choice((V62, V61, ",".join(chance.sample(NEEDED, len(NEEDED)))))
        rows = [{k: chance.choice(v) for k, v in values.items()} for _ in range(chance.randrange(12))]
        return sheet(rows, header, chance.choice(("\r\n", "\n")))

    files = {f"f{i}.csv": upload() for i in range(chance.choice((1, 1, 1, 2, 3)))}
    choose = None
    if chance.random() < 0.75:
        choose = {k: chance.sample(words, chance.randrange(7)) for k in ("categories", "tags", "budgets")}
        choose["deposits"] = chance.random() < 0.6
    return case(files, choose)


def dumped(v):
    return json.dumps(v, separators=(",", ":"))


def kind_of(w, common):
    if isinstance(w, common.NotRead):
        return ["notread", str(w), w.file]
    return ["check" if isinstance(w, common.Check) else "plain", str(w)]


def parsed(module, common, choose, files):
    """What the importer says of an upload"""
    with tempfile.TemporaryDirectory() as work:
        paths = {}
        for rel, text in files.items():
            paths[rel] = os.path.join(work, rel)
            os.makedirs(os.path.dirname(paths[rel]), exist_ok=True)
            with open(paths[rel], "wb") as f:
                f.write(bytes.fromhex(text["hex"]) if isinstance(text, dict) else text.encode("utf-8"))
        try:
            score = module.detect(paths)
        except Exception:   # weakened: as importers.scores has a detect that fails
            score = 0.0
        try:
            with common.reading_heard() as reading:
                out = module.parse(paths, choose)
            said = {"data": dumped(out["data"]), "warnings": [kind_of(w, common) for w in out["warnings"]],
                    "took": sorted(reading.read), "choices": dumped(out["choices"])}
            if "choice" in out:
                said["choice"] = dumped(out["choice"])
        except ValueError as e:
            said = {"refused": str(e).replace(work + os.sep, "")}
        except Exception:   # weakened: what Python fails on with no words is recorded as that
            said = "crash"
        return [score, said]


def line(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import _payments, common, payments_firefly
    chance = random.Random("payments-firefly")
    uploads = (fixtures() + amounts() + days() + kinds_and_currencies() + names_and_choosing() + texts()
               + order_and_keys() + files_and_headers() + [made(chance) for _ in range(500)])
    out = [line("ff", args, parsed(payments_firefly, common, *args)) for args in uploads]
    out.append(line("kinds", [], _payments.KINDS["firefly"]))
    return out
