"""payments_csv: a name, its arguments as a JSON list, then what 0.4.2's payments spreadsheet importer and the rules the
payments importers share give, every file made up.

  csv     [mapping or null, money_out or null, choice or null, hints, dates or null, preferred order or null,
          {file: text, or {"hex": its bytes}}]: detect's score, the files reads names, and the parse: the data, signs,
          choices and choice as json.dumps writes them, the warnings [kind, text, file], the files taken and the date
          questions; or the refusal's words; or "crash" where Python fails with no words of its own
  masked  [text]: [_payments.masked, _payments.masked_account]
  hits    [text, word]: _payments.hits
  group   [category, memo, payee]: _payments.group_of
  check   [choice sent, offered]: _payments.check, as json.dumps writes it, or "refused"
  field   [header]: the column payments_csv._field reads it as, or null"""
import json, os, random, sys, tempfile

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")

HEAD = "Date,Payee,Amount,Account,Memo,Category\n"
PLAIN = "Date,Payee,Amount\n"
MF, DF = "month first", "day first"
NONE = {"all": False}


def row(*cells):
    return ",".join(cells) + "\n"


def paid(day="2026-03-14", payee="Lakeside Clinic", amount="-40.00", account="Checking", memo="Copay", category="Medical"):
    return row(day, payee, amount, account, memo, category)


def case(files, mapping=None, money_out=None, choose=None, hints=(), dates=None, prefer=None):
    return [mapping, money_out, choose, list(hints), dates, prefer, files]


def one(text, **kw):
    return case({"pay.csv": text}, **kw)


def fixtures():
    """The four recorded exports: a first read, and reads with rows chosen"""
    out = []
    for name in ("budget-app", "bank-download", "actual-budget", "actual-budget-account"):
        folder = os.path.join(FIXTURES, "importers", "payments-csv", name)
        files = {}
        for rel in sorted(os.listdir(folder)):
            with open(os.path.join(folder, rel), "rb") as f:
                files[rel] = {"hex": f.read().hex()}
        out.append(case(files, choose={}))
        out.append(case(files, choose={"all": False, "categories": ["Medical", "Pharmacy", "Doctor"], "words": []},
                        hints=["lakeside"]))
        out.append(case(files, choose={"all": False, "categories": [], "words": ["clinic", "pharmacy"]}))
    return out


def amounts_and_signs():
    out = []
    debit = lambda *amounts: PLAIN + "".join(row(f"2026-01-{i + 1:02d}", f"Payee {i}", a) for i, a in enumerate(amounts))
    for sample in (("-1", "-2", "-3"), ("1", "2", "3"), ("-1", "-2", "3"), ("1", "2", "-3"), ("-1", "2"), ("-1",),
                   ("1",), ("0", "-1"), ("0",), ("-1", "-2", "0.004", "0.005")):
        for money_out in (None, "negative", "positive", "x", "", {"pay.csv": "positive"}, {"other.csv": "positive"}, 0, []):
            out.append(one(debit(*sample), money_out=money_out))
    for words in (("Refund", ""), ("", "Refund"), ("Refund", "Refund"), ("reimbursement", ""), ("Return", ""),
                  ("preturn", ""), ("reversal", ""), ("credit", ""), ("REFUND", ""), ("rever\u017fal", "")):
        out.append(one(HEAD + paid(amount="-5", memo=words[0], category="") + paid(amount="7", memo=words[1], category="")))
    # a money-in column, and a Transaction Type
    inflow = "Date,Payee,Outflow,Inflow\n"
    out.append(one(inflow + row("2026-01-02", "A", "10", "") + row("2026-01-03", "A", "", "4") + row("2026-01-04", "B", "-3", "0")
                   + row("2026-01-05", "C", "0", "5") + row("2026-01-06", "D", "x", "2") + row("2026-01-07", "E", "x", "")
                   + row("2026-01-08", "F", "", "") + row("2026-01-09", "G", "3", "x")))
    out.append(one("Date,Payee,Amount,Refund\n" + row("2026-01-02", "A", "-10", "No") + row("2026-01-03", "B", "20", "Yes")))
    out.append(one("Date,Payee,Amount,Credit\n" + row("2026-01-02", "A", "10", "") + row("2026-01-03", "B", "", "1e13")))
    out.append(one('Date;Payee;Amount;Credit\n2026-01-02;A;10,50;\n2026-01-03;A;;1.250\n'))
    out.append(one('Date;Payee;Amount;Credit\n2026-01-02;A;10.50;\n2026-01-03;A;;1,250\n'))
    typed = "Date,Payee,Amount,Transaction Type\n"
    for kind in ("debit", "DEBIT", "credit", "ACH_CREDIT", "ACH DEBIT", "debits", "dr", "CR", "POS", "", "CHECK",
                 "debit credit", "payments", "refunds", "sale", "in", "ins", "crs", "drs", "outs", "deposit", "Contribution", "cr\u00e9dit"):
        out.append(one(typed + row("2026-01-02", "A", "5", kind)))
        out.append(one(typed + row("2026-01-02", "A", "-5", kind) + row("2026-01-03", "B", "-6", "")
                       + row("2026-01-04", "C", "7", "x")))
        out.append(one(typed + row("2026-01-02", "A", "5", kind) + row("2026-01-03", "B", "6", "")
                       + row("2026-01-04", "C", "7", "x") + row("2026-01-05", "D", "-8", "x"), choose={"all": False, "words": ["b"]}))
        out.append(one(typed + row("2026-01-02", "A", "5", "debit") + row("2026-01-03", "B", "6", kind), money_out="positive"))
    return out


def put_in():
    """Contributions and deposits, and what is a payee's money coming back"""
    out = []
    texts = ["Employer contribution", "Employer's contribution", "employers  contribution", "Employer-contribution",
             "Patient contribution", "Patient\u2019s contribution", "patients - contribution", "patient    contribution",
             "Contribution", "Contributions", "recontribution", "Deposit", "deposits", " Deposit ", "HSA deposit",
             "FSA Deposit", "payroll deposit", "employee deposit", "direct deposit", "Direct Deposit Acme", "HSA",
             "Deposit for a crown", "deposit refund", "contribution returned", "depo\u017fit", "DEPOS\u0130T", "Payroll",
             "employer", "HSAs deposit", "my direct deposits", "contribution reimbursed"]
    for t in texts:
        # a file where money out is negative, and the text in each place in turn
        for at in ("payee", "memo", "category"):
            base = {"payee": "Acme", "memo": "", "category": ""}
            base[at] = t
            plus = paid(day="2026-02-01", amount="100", account="HSA", **base)
            out.append(one(HEAD + paid() + paid(payee="Other", amount="-3") + plus))
            out.append(one(HEAD + paid(amount="40") + plus))
            out.append(one(HEAD + paid() + paid(payee="Other", amount="-3") + paid(amount="-100", **base)))
        out.append(one(HEAD + paid(payee=t, amount="100", memo="", category="")))
        out.append(one(HEAD + paid(payee=t, amount="-100", memo="", category="")))
        out.append(one(HEAD + paid() + paid(amount="40", memo=t)))
        out.append(one("Date,Payee,Amount,Transaction Type\n" + row("2026-01-02", "A", "-5", "debit") + row("2026-01-03", t, "40", t)))
    # across two columns, as the texts are read as one
    for payee, memo, category in (("patient", "contribution", ""), ("HSA", "deposit", ""), ("Acme direct", "deposit", ""),
                                  ("employer", "contribution", ""), ("x", "employer", "contribution")):
        out.append(one(HEAD + paid() + paid(payee="O", amount="-2") + paid(payee=payee, amount="9", memo=memo, category=category)))
    # the same payee paid and paid back: one deposit, or several no more than what was paid
    pay = lambda amount, memo, payee="Lakeside Clinic 22": paid(payee=payee, amount=amount, memo=memo, category="")
    back = "Deposit"
    for deposits in (("40",), ("90",), ("20", "20"), ("20", "20.004"), ("20", "20.01"), ("30", "30"), ("0.1", "0.2")):
        for paid_out in (("-40",), ("-0.3",), ("-20", "-20")):
            out.append(one(HEAD + "".join(pay(a, "Copay", "Lakeside Clinic 7") for a in paid_out)
                           + "".join(pay(a, back) for a in deposits)))
    out.append(one(HEAD + pay("-40", "Copay") + pay("40", "deposit") + pay("5", "Contribution")))
    out.append(one(HEAD + pay("-40", "Copay") + pay("40", "HSA deposit")))
    out.append(one(HEAD + pay("-40", "Copay", "123 456") + pay("40", "deposit", "99")))
    out.append(one(HEAD + pay("-40", "Copay", "Deposit Bank") + pay("40", "deposit", "Bank deposits")))
    out.append(one(HEAD + pay("-40", "Contribution", "A") + pay("40", "deposit", "A")))
    out.append(one(HEAD + pay("40", "deposit", "A") + pay("40", "deposit", "B")))
    out.append(one(HEAD + pay("40", "HSA deposit", "A") + pay("40", "HSA deposit", "B"), choose=NONE))
    out.append(one(HEAD + pay("40", "Employer contribution", "A") + pay("-4", "x", "B"), choose={"all": False, "words": ["a"]}))
    # where other payees settle the file's sign, so that the deposits are money in
    others = "".join(paid(payee=f"Other {i}", amount="-9", memo="", category="") for i in range(6))
    for paid_out, deposits in (("-0.3", ("0.1", "0.2")), ("-1.2", ("0.1", "1.1")), ("-40", ("20", "20.01")),
                               ("-40", ("20", "20"))):
        out.append(one(HEAD + others + pay(paid_out, "Copay") + "".join(pay(a, back) for a in deposits)))
    came = HEAD + others + pay("-40", "Copay") + pay("20", back) + pay("30", "HSA deposit")
    out.append(one(came))
    out.append(one(came, choose={"all": False, "words": ["lakeside"]}))
    out.append(one(HEAD + others + pay("-40", "Copay") + pay("40", back), choose={"all": False, "words": ["lakeside"]}))
    # a refund written negative is read as the positive amount it gives back
    out.append(one(HEAD + pay("-40", "x", "A") + pay("-5", "refund", "B") + pay("7", "x", "C") + pay("100", "Deposit", "D")))
    # a file that pays nobody but those who pay in, its sign chosen by nothing that is a choice
    alone = HEAD + pay("-40", "", "A") + pay("-30", "", "A") + pay("100", "Deposit", "A") + pay("100", "Deposit", "A")
    for money_out in (None, "", 0, [], "x", "positive"):
        out.append(one(alone, money_out=money_out))
    out.append(one(HEAD + pay("-40", "", "A") + pay("-30", "", "B") + pay("0", "", "Employer contribution")))
    out.append(one(HEAD + pay("-1", "", "Aa") + pay("-2", "", "Bb") + pay("-3", "", "Cc") + pay("5", "", "Dd"),
                   choose={"all": False, "words": ["aa"]}))
    out.append(one(HEAD + pay("-40", "x", "A") + pay("-40", "x", "B") + pay("9", "patient contributionpatient contribution", "C")))
    return out


def rows_and_keys():
    out = []
    twice = HEAD + paid() + paid() + paid() + paid(amount="-41")
    out.append(one(twice))
    out.append(case({"b.csv": twice, "a.csv": HEAD + paid() + paid(day="2026-03-15")}))
    out.append(case({"a.csv": HEAD + paid(), "b.csv": HEAD + paid()}, choose={"all": False, "words": ["zzz"]}))
    out.append(case({"a.csv": HEAD + paid(payee="LAKESIDE CLINIC ", memo="copay"), "b.csv": HEAD + paid()}))
    for text in ("CARD 4111111111111111", "ACH 000123454471", "ref 12345678", "ref 123456789", "Ref 4111 - 1111 - 1111 - 1111",
                 "acct 123\u00a0456\u00a0789", "x\u200b123456789", "99999", "9999", "a  b\u0007c"):
        for column in ("payee", "memo", "account", "category"):
            out.append(one(HEAD + paid(**{column: text})))
            out.append(one(HEAD + paid(**{column: text}) + paid(**{column: text})))
    out.append(one(HEAD + paid(account="HSA card 000099990921") + paid(account="HSA card 000011110921")))
    out.append(one(HEAD + paid(payee="\u200b\u202e") + paid(payee="") + paid(payee=" x ")))
    out.append(one(HEAD + paid(payee="P" * 300, memo="m" * 600, account="a" * 200, category="c" * 200)))
    for amount in ("0", "-0", "(0)", "0.004", "-0.004", "0.005", "-", "", "n/a", "abc", "1.2.3", "1e12", "1e13",
                   "-1000000000001", "$1,250.00", "($5.00)", "USD 5", "5,50", "12.345.678", "1.250", "\u0661\u0662",
                   "1,2,3", "+5"):
        out.append(one(PLAIN + row("2026-01-02", "A", f'"{amount}"') + row("2026-01-03", "B", "-1")))
        out.append(one(PLAIN + row("2026-01-02", "A", f'"{amount}"') + row("2026-01-03", "B", '"-1,25"')))
    out.append(one('Date;Payee;Amount\n2026-01-02;A;-1.250\n2026-01-03;B;-3,50\n2026-01-04;C;(1.250)\n'))
    out.append(one('Date;Payee;Amount\n2026-01-02;A;1.250\n2026-01-03;B;-3,50\n'))
    # HSA and FSA, and what a payment was for
    hsa = "Date,Payee,Amount,HSA,Memo,Category\n"
    for tag in ("HSA", "hsa", "FSA", "h\u017fa", "Fsa card", "HSAx", "x HSA", "FSA HSA", "yes", "", "hsa-fsa"):
        out.append(one(hsa + row("2026-01-02", "A", "-5", tag, "", "")))
    for category in ("Dental", "DENTAL", "dental insurance Premiums", "Premium Eyewear", "Vision", "Other medical",
                     "Pharmacy", "rx", "Rx refill", "brx", "rxa", "Eye  care", "eye care", "eyecare", "Contact lens",
                     "Device", "supplies", "Insurance premium", "insurance - premium", "insurancepremium",
                     "reinsurance premium", "Food", "", "PHARM\u0130CY", "\u017fupplies", "health insurance premiums"):
        out.append(one(HEAD + paid(category=category)))
        out.append(one(HEAD + paid(category="", memo=category)))
        out.append(one(HEAD + paid(category="", memo="", payee=category or "A")))
    return out


def choosing():
    out = []
    text = (HEAD + paid() + paid(payee="Corner Pharmacy", category="Pharmacy", memo="Rx")
            + paid(payee="Harbor Market", category="Groceries", memo="Weekly") + paid(payee="Rent Co", category="", memo="")
            + paid(payee="Zero", amount="0", category="Zeroes") + paid(day="", category="Undated")
            + paid(day="nope", category="Bad") + paid(payee="Declined Co", memo="x", category="Declined"))
    for choose in (None, {}, {"all": True}, {"all": 0}, {"all": False}, {"all": False, "categories": ["Pharmacy"]},
                   {"all": False, "words": ["harbor"]}, {"all": False, "words": ["ARBOR"]}, {"all": False, "words": ["rent co"]},
                   {"all": False, "categories": ["Medical", "Groceries"], "words": ["corner", "", "!!"]},
                   {"categories": [""], "all": False}, {"all": False, "categories": "Medical"}, {"words": ["x"], "other": 1}):
        out.append(one(text, choose=choose, hints=["Harbor", "harbor market", "the corner", "", "zz", "x" * 50]))
    out.append(one(text, hints=["rent"] * 40 + ["harbor"]))
    # a chosen or offered word is looked for in the payee and memo as kept, long numbers masked
    numbered = (HEAD + paid(payee="Acme 1234567890", memo="", category="") + paid(payee="Borealis", memo="ref 1239997890", category="")
                + paid(payee="Cedar", memo="", category=""))
    for word in ("123", "7890"):
        out.append(one(numbered, choose={"all": False, "words": [word]}))
        out.append(one(numbered, hints=[word]))
    status = "Date,Payee,Amount,Status\n"
    for said in ("Declined", "failed", "Canceled", "cancelled", "VOIDED", "rejected", "not rejected yet", "unrejected",
                 "declines", "Posted", "", "payment failed.", "FA\u0130LED"):
        out.append(one(status + row("2026-01-02", "A", "-5", said) + row("2026-01-03", "B", "-6", "Posted")))
    out.append(one("Date,Payee,Amount,Payment Status,Status\n" + row("2026-01-02", "A", "-5", "ok", "failed")))
    out.append(one(PLAIN.strip() + ",Status\n" + row("2026-01-02", "A", "-5", "failed"), mapping={"memo": "Status"}))
    out.append(one("Date,Payee,Amount,Category\n" + "".join(row("2026-01-02", f"P{i}", "-1", f"Cat {i:03d}") for i in range(505))))
    out.append(one("Date,Payee,Amount,Category\n" + row("2026-01-02", "A", "-1", "Cat  two") + row("2026-01-02", "B", "-1", "cat two")
                   + row("2026-01-02", "C", "-1", "Cat two") + row("2026-01-02", "D", "-1", "")))
    return out


def dates():
    out = []
    for written in ("3/11/2026|04/05/2026", "3/11/2026|14/3/2026", "06.07.2026", "3/3/2026", "2026-03-11|January 5, 2026",
                    "0/5/2026|3/11/2026", "2026-02-30|not a date|\u00a0|20260105"):
        text = PLAIN + "".join(row(f'"{d}"', "Lab", str(-40 - i)) for i, d in enumerate(written.split("|")))
        out.append(one(text))
        for sep in "/-.":
            if sep in written:
                for prefer in (MF, DF):
                    out.append(one(text, prefer=prefer))
                    out.append(one(text, dates={"pay.csv": {sep: prefer}}, prefer=MF if prefer == DF else DF))
    return out


def files_and_headers():
    out = []
    good = HEAD + paid()
    odd = "When,Who,Sum,Extra\n2026-01-02,Lab,-3,kept\n"
    by_name = {"date": "When", "payee": "Who", "amount": "Sum"}
    for mapping in (by_name, {"date": 0, "payee": 1, "amount": 2}, {"date": "Nope"},
                    {"date": " when ", "payee": "WHO!", "amount": "sum"}, {**by_name, "memo": "", "group": None, "nonsense": "Who"},
                    {**by_name, "memo": 9}, {"amount": 5}, {"payee": "x'y"}, {}, {**by_name, "memo": "Extra", "refund": 2}):
        out.append(one(odd, mapping=mapping))
    out.append(one("Bank export\n\n" + good))
    out.append(one("date,paid,amount\n" + good))
    out.append(one("date,amount\n1,2\n"))
    out.append(one("date,payee\n1,2\n"))
    out.append(one("date,total\n2026-01-02,2\n"))
    out.append(one("payee,amount,date,billed\nA,1,2026-01-02,3\n"))
    out.append(one("payee,amount,date,unit\nA,1,2026-01-02,3\n"))
    out.append(one("date,description,amount,You Owe\n2026-01-02,A,-1,2\n"))
    out.append(one("date,description,amount,Reference\n2026-01-02,A,-1,2\n"))
    for column in ("unit", "range", "flag", "loinc", "billed", "you owe"):
        out.append(one(f"date,payee,amount,{column}\n2026-01-02,A,-1,2\n"))
    out.append(case({"a.csv": "a" * 131073 + "," + PLAIN, "b.csv": good}))
    out.append(one("x\n" * 10 + good))
    out.append(one("x\n" * 9 + good))
    for d in (";", "\t"):
        out.append(one(good.replace(",", d)))
    out.append(one("Date,Paid to,Amount ($),Paid with,Memo\n2026-01-02,A,1,Card,m\n"))
    out.append(one('Date,"Payee, name",Amount,Payee\n2026-01-02,A,-1,B\n'))
    out.append(one(PLAIN + '2026-01-02,"Lab\n line two",-1\n2026-01-03,"open,-1\n2026-01-04,Lab,-1\n'))
    out.append(one(PLAIN + "2026-01-02," + "a" * 131073 + ",1\n"))
    out.append(one("a" * 131073 + "," + PLAIN))
    out.append(one((good).replace("\n", "\r\n")))
    out.append(one("\ufeff" + good))
    more = "".join(f",Extra  {i} {'n' * (70 if i == 0 else 0)}" for i in range(15))
    out.append(one(PLAIN.strip() + more + ",Empty,,Currency,Cleared,Reconciled,Category Group,Split Amount\n2026-01-02,Lab,-1"
                   + ",v" * 15 + ", ,unnamed,eur,y,y,y,y\n"))
    for cell in ("EUR", "\u20ac", "usd", "Euro", "", "ZZZ", "US$"):
        out.append(one(PLAIN.strip() + ",Currency\n2026-01-02,Lab,\u00a31," + cell + "\n2026-01-03,Lab,2 GBP," + "\n"))
        out.append(one(PLAIN.strip() + ",Currency\n2026-01-02,Lab,-1," + cell + "\n", choose={"all": False}))
    out.append(one(PLAIN))
    out.append(one(PLAIN + ",,\n"))
    out.append(one(PLAIN + "nope,Lab,1\n2026-01-02,,1\n"))
    out.append(one(PLAIN + "nope,Lab,1\n", choose=NONE))
    out.append(one(""))
    out.append(one("\n\n \n"))
    out.append(one("Claim,Note\n1,made up\n"))
    out.append(one(",,\n"))
    out.append(case({}))
    out.append(case({"a.json": "{}"}))
    out.append(case({"b.csv": "x,y\n", "a.csv": good}))
    out.append(case({"b.csv": "x,y\n", "a.csv": "", "c.TXT": "p\n"}))
    out.append(case({"b.tsv": good.replace(",", "\t"), "sub/a.csv": good}))
    text = PLAIN + "2026-01-02,Dr. Ren\u00e9e \u20ac,-1\n"
    ok = (PLAIN + "2026-01-03,Lab,-2\n").encode()
    broken = [b"\xff\xfe" + text.encode("utf-16-le")[:-1], b"\xff\xfea\x00\x00\xd8"]
    for raw in [text.encode("utf-16"), b"\xfe\xff" + text.encode("utf-16-be"), text.encode("cp1252"),
                text.encode("utf-8-sig")] + broken:
        out.append(case({"pay.csv": {"hex": raw.hex()}}))
        out.append(case({"a.csv": {"hex": raw.hex()}, "b.csv": {"hex": ok.hex()}}))
    return out


PAYEES = ["Lakeside Clinic", "Corner Pharmacy", "Acme Payroll", "Harbor Market", "Lakeside Clinic 0042", "Deposit", "",
          "Dr 123456789", "HSA", "Employer"]
MEMOS = ["", "", "Copay", "Refund", "Deposit", "HSA deposit", "Employer contribution", "patient contribution",
         "Contribution", "card 4111 1111 1111 1111", "return", "credit", "Premium"]
GROUPS = ["", "Medical", "Pharmacy", "Income", "Insurance premium", "Dental"]
ODD_DATES = ["", "2026-02-30", "January", "0/0/2026"]
DAYS = ["2026-01-05", "2026-01-05", "2026-01-06", "2026-02-10", "1/5/2026", "05/01/2026", "13/1/2026"]
AMOUNTS = ["10", "-10", "10.00", "-25.50", "25.50", "-100.25", "1234.567", "0", "$1,250.00", "($5.00)", "12,50", "-1.250", "40", "-40"]
ODD_AMOUNTS = ["", "abc", "-", "1e13", "n/a", "EUR 4", "1.250,00", "-0", "0.005"]


def made(chance):
    """A made upload of one to three spreadsheets"""
    columns = ["Date", "Payee", "Amount"]
    extras = ["Memo", "Category", "Account", "Transaction Type", "Inflow", "Status", "HSA", "Currency", "Member"]
    odd = chance.choice([0.0, 0.02, 0.15])
    pick = lambda usual, strange: chance.choice(strange if chance.random() < odd else usual)

    def cell(name):
        if name == "Date":
            return pick(DAYS, ODD_DATES)
        if name == "Amount":
            return pick(AMOUNTS, ODD_AMOUNTS)
        if name == "Inflow":
            return chance.choice(["", "", "", "5", "40", "0", "x"])
        return chance.choice({
            "Payee": PAYEES, "Memo": MEMOS, "Category": GROUPS, "Account": ["", "Checking", "HSA card 99990921", "Visa 4111"],
            "Transaction Type": ["", "", "debit", "credit", "ACH_CREDIT", "POS"], "Status": ["", "Posted", "Declined"],
            "HSA": ["", "HSA", "FSA"], "Currency": ["", "USD", "EUR", "Euro"], "Member": ["", "Sam"]}[name])

    pool_columns = columns + chance.sample(extras, chance.randrange(5))
    pool = [{name: cell(name) for name in pool_columns} for _ in range(chance.choice([1, 2, 3, 4, 6, 9]))]
    files = {}
    for rel in chance.sample(["a.csv", "b.csv", "c.csv"], chance.choice([1, 1, 1, 2, 3])):
        head = list(pool_columns)
        if chance.random() < 0.3:
            chance.shuffle(head)
        d = chance.choice([",", ",", ";", "\t"])
        written = lambda c: '"' + c.replace('"', '""') + '"' if d in c or '"' in c else c   # noqa: E731
        rows = []
        for base in chance.choices(pool, k=chance.randrange(1, len(pool) + 3)):
            r = dict(base)
            if chance.random() < 0.3:
                for name in chance.sample(head, 1):
                    r[name] = cell(name)
            rows.append(d.join(written(r[name]) for name in head))
        files[rel] = "\n".join([d.join(head)] + rows) + "\n"
    money_out = chance.choice([None, None, None, "negative", "positive", {"a.csv": "positive"}])
    choose = chance.choice([None, None, {}, {"all": False, "categories": ["Medical", "Pharmacy"], "words": []},
                            {"all": False, "words": ["lakeside", "hsa"]}, {"all": False}])
    prefer = chance.choice([None, None, MF, DF])
    answers = {rel: {chance.choice("/-."): chance.choice([MF, DF])} for rel in files} if chance.random() < 0.2 else None
    return case(files, None, money_out, choose, chance.choice([[], [], ["clinic", "market"]]), answers, prefer)


SEPARATORS = [" ", " ", "-", "-", "  ", "   ", "    ", " - ", ".", "/", "_", "*", "#", "(", ")", ",", ":", "\u2010",
              "\u2013", "\u2014", "\u2015", "\u2016", "\u2212", "\u2043", "\u00a0", "\t", "\n", "\u200b", "\u202e", "\u00ad",
              "\x07", "\u2028", "x", "\u00b7", "\u2026", "\u4e09"]
DIGITS = ["0123456789"] * 6 + ["\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669",
                               "\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19", "\u00b2\u00b3\u2460"]


def numbers(chance):
    """Made-up texts with runs of digits"""
    out = ["", " ", "no digits here", "Checking \u20264471", "ref \u20260921", "4111-1111-1111-1111", "4111 1111 1111 1111"]
    out += ["ref 000099990921", "4111 - 1111 - 1111 - 1111"]
    for n in (4, 5, 8, 9, 20):
        digits = ("1234567890" * 3)[:n]
        for sep in ["", " ", "-", " - ", "  ", "   ", "    ", "--", "\u2212", "\u2014", ".", "_", "/", "\u00a0", "\u200b",
                    "- -", " -- ", "\t\t\t\t", ") ("]:
            out.append("ACH " + sep.join(digits) + " X")
            out.append(sep.join(digits[i:i + 4] for i in range(0, n, 4)))
        out.append(f"  a\u0007  {digits}  ")
    for _ in range(1200):
        parts = []
        for _ in range(chance.choice([1, 1, 2, 3])):
            if chance.random() < 0.5:
                parts.append(chance.choice(["Card ", "ref ", "Checking ", "", " ", "x"]))
            alphabet = chance.choice(DIGITS)
            between = chance.choice([[""], ["", " "], ["", "-"], SEPARATORS, ["", "", " ", "\u200b"]])
            n = chance.choice([1, 3, 4, 5, 6, 8, 9, 10, 12, 16, 20])
            run = chance.choice(alphabet)
            for _ in range(n - 1):
                run += (chance.choice(between) if chance.random() < 0.5 else "") + chance.choice(alphabet)
            parts.append(run)
            parts.append(chance.choice(["", " ", "  end", "\u200b", "-", "A"]))
        out.append("".join(parts))
    return out


HITS = [("Corner Pharmacy", "pharm"), ("Corner Pharmacy", "harm"), ("Lakeside-Clinic", "side clin"),
        ("Lakeside-Clinic", "lakeside clinic"), ("a_b", "b"), ("STRA\u00dfE", "stra"), ("\u0130stanbul", "i"), ("x", ""),
        ("x", "!!"), ("", "a"), ("urgent   care now", "urgent care"), ("\u00c9cole", "\u00e9"), ("abc123", "123"),
        ("abc 123", "123"), ("o'hara", "hara"), ("\u03a3\u039f\u03a3", "\u03c3\u03bf\u03c2")]

OFFERED = {"total": 3, "from": "2026-01-01", "to": "2026-01-02",
           "lists": [{"key": "categories", "label": "Categories", "items": [{"name": "Medical", "n": 2}, {"name": "b", "n": 1},
                                                                          {"name": "A", "n": 1}], "more": 0}],
           "flags": [{"key": "all", "label": "Every row is care", "on": True}],
           "words": {"label": "Payees with these words", "of": 3, "suggested": []}}


def checks():
    sent = [{}, [], None, "x", {"all": False}, {"all": 1}, {"all": False, "categories": ["b", "Medical", "b", "A"]},
            {"categories": []}, {"categories": ["nope"]}, {"categories": "Medical"}, {"categories": [1]}, {"other": []},
            {"words": []}, {"words": ["  Lake  side ", "lake side", "LAKE-SIDE", "a"]}, {"words": ["x" * 40]},
            {"words": ["x" * 41]}, {"words": [""]}, {"words": ["!!"]}, {"words": [1]}, {"words": "a"}, {"words": ["w"] * 60},
            {"words": ["w"] * 61}, {"categories": ["b"] * 500}, {"categories": ["b"] * 501}, {"words": ["a\u200bb"]}]
    offered = [OFFERED, {**OFFERED, "words": None}, {**OFFERED, "lists": [], "flags": []}]
    return [[s, o] for o in offered for s in sent]


def kind_of(w, common):
    if isinstance(w, common.NotRead):
        return ["notread", str(w), w.file]
    return ["check" if isinstance(w, common.Check) else "plain", str(w)]


def dumped(v):
    return json.dumps(v, separators=(",", ":"))


def parsed(module, common, mapping, money_out, choose, hints, dates, prefer, files):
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
                out = module.parse(paths, mapping, money_out, choose, hints, dates, prefer)
            said = {"data": dumped(out["data"]), "warnings": [kind_of(w, common) for w in out["warnings"]],
                    "took": sorted(reading.read)}
            for part in ("signs", "dates", "choices", "choice"):
                if part in out:
                    said[part] = dumped(out[part])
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
    from server.importers import _payments, common, payments_csv
    chance = random.Random("payments-csv")
    uploads = (fixtures() + amounts_and_signs() + put_in() + rows_and_keys() + choosing() + dates() + files_and_headers()
               + [made(chance) for _ in range(400)])
    out = [line("csv", args, parsed(payments_csv, common, *args)) for args in uploads]
    for text in numbers(chance):
        out.append(line("masked", [text], [_payments.masked(text), _payments.masked_account(text)]))
    for text, word in HITS:
        out.append(line("hits", [text, word], _payments.hits(text, word)))
    for sent, offered in checks():
        try:
            said = dumped(_payments.check(sent, offered))
        except ValueError:
            said = "refused"
        out.append(line("check", [sent, offered], said))
    groups = ["", "Dental", "dENTAL", "Premium", "dental insurance premium", "Food", "Other medical", "vision"]
    texts = ["", "pharmacy", "rx", "brx", "rx2", "ins premium", "insurance\u00a0premium", "insurance -- premiums", "optician",
             "x" * 3 + " dentist", "lens", "contact  lens", "de\u017fign device", "prescr\u0130pt\u0131on"]
    for category in groups:
        for memo in texts:
            out.append(line("group", [category, memo, "A"], _payments.group_of(category, memo, "A")))
    headers = [s for spellings in payments_csv.FIELDS.values() for s in spellings]
    headers += ["Amount ($)", "$ Amount", "Paid$to", "Amount (USD) [x]", "Payee (" + "y" * 200 + ")", "Total  paid", "", "\u212aind",
                "Date of Payment!", "billed", "Debit/Credit", "x" * 201]
    for header in headers + [h.upper() + " (USD)" for h in headers[::5]]:
        out.append(line("field", [header], payments_csv._field(header)))
    return out
