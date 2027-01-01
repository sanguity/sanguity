"""payments_qif: a name, its arguments as a JSON list, then what 0.4.2's QIF payments importer gives, every file made up.

  qif  [choice or null, hints, {file: text, or {"hex": its bytes}}]: detect's score, and the parse: the data, choices and
       choice as json.dumps writes them, the warnings [kind, text, file] and the files taken; or the refusal's words; or
       "crash" where Python fails with no words of its own"""
import json, os, random, sys, tempfile

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-qif")

MF, DF = "month first", "day first"
BANK = "!Type:Bank\n"


def rec(d="3/14/2026", t="-40.00", p="Lakeside Clinic", m=None, n=None, cat=None, parts=(), more=()):
    """One record; parts are (category, memo, amount)"""
    out = []
    for code, value in (("D", d), ("T", t), ("N", n), ("P", p), ("M", m), ("L", cat)):
        if value is not None:
            out.append(code + value)
    for s, e, a in parts:
        out.append("S" + s)
        if e is not None:
            out.append("E" + e)
        if a is not None:
            out.append("$" + a)
    return "".join(line + "\n" for line in [*out, *more, "^"])


def account(name, kind="Bank"):
    return f"!Account\nN{name}\nT{kind}\n^\n"


def case(files, choose=None, hints=()):
    return [choose, list(hints), files]


def one(text, **kw):
    return case({"pay.qif": text}, **kw)


def bank(*records, **kw):
    return one(BANK + "".join(records), **kw)


def both(text, choose, **kw):
    """A first read, and one with rows chosen"""
    return [one(text, **kw), one(text, choose=choose, **kw)]


CATS = {"categories": ["Medical", "Health"]}
ALL = {"whole": ["pay.qif"], "words": ["lakeside"]}


def fixtures():
    """The four recorded exports: a first read, and two with rows chosen"""
    out = []
    chosen = {
        "bank-no-categories": ("checking.qif", {"words": ["pharmacy", "clinic", "dental"]}, {"whole": [], "words": []}),
        "card-dates-either-way": ("card.qif", {"words": ["pharmacy", "clinic"], "dates": [MF]},
                                  {"whole": ["card.qif"], "dates": [DF]}),
        "european-decimal-comma": ("giro.qif", {"categories": ["Health"]}, {"categories": ["Health:Pharmacy", "Housing"]}),
        "quicken-categories": ("export.qif", {"categories": ["Medical"]},
                               {"categories": ["Medical:Pharmacy", "Groceries"], "words": ["lakeside"]}),
    }
    for name, (rel, *choices) in chosen.items():
        with open(os.path.join(FIXTURES, name, rel), "rb") as f:
            raw = f.read()
        files = {rel: {"hex": raw.hex()}}
        out += [case(files)] + [case(files, choose=c) for c in choices]
    return out


DATES = ["3/14/2026", "3/ 2'26", "3/13'26", "12/21'2020", "3/2'6", "3/2'026", "3/2' 26", "1/ 2'26", " 1/2/26 ", "1/2/69",
         "1/2/70", "2/3/2026", "4/5/2026", "13/2/2026", "2/13/2026", "7/7/2026", "0/5/2026", "5/0/2026", "0/0/2026",
         "30/2/2026", "2/30/2026", "13/13/2026", "2.3.2026", "13.2.2026", "2-3-2026", "2026-03-14", "2026/03/14",
         "2026-13-01", "2026-02-30", "20260314", "20261314", "14 March 2026", "14-Mar-26", "March 14, 2026",
         "Mar 14 2026", "3/14/2026 10:00", "3/14/2026T10:00", "2026-03-14 00:00:00", "3/14/2026,", "4/1/0026",
         "4/1/0000", "0026-04-01", "4/1/999", "4/1/26000", "'26", "3'14'26", "3/14-2026", "3. 14. 2026", "3 /14/2026",
         "3- 2- 2026", "\u0663/14/2026", "x", "", "?", "4/1'0026", "99/99/99", "3/14/9999", "3/14/1000",
         "3/14/2026\u00a0", "3/\u00a014/2026",
         # a year below 1000 in a run of eight digits, and a separator before the apostrophe
         "00260401", "09990101", "10000101", "1/13/'26", "3/2/'26", "3.2.'26", "3-2-'2026"]


def dates():
    out = []
    for d in DATES:
        text = BANK + rec(d=d)
        out += both(text, {"whole": ["pay.qif"]})
        out.append(one(text, choose={"words": ["lakeside"], "dates": [DF]}))
    beside = lambda *days: BANK + "".join(rec(d=d, p=f"Payee {i}", t=f"-{i + 1}") for i, d in enumerate(days))
    sets = [("3/ 2'26", "3/13'26"), ("2/3/2026", "4/5/2026"), ("2/3/2026", "13/5/2026"), ("2/3/2026", "5/13/2026"),
            ("13/1/2026", "1/13/2026", "2/3/2026"), ("2.3.2026", "4/5/2026"), ("2.3.2026", "13.5.2026", "4/5/2026"),
            ("2-3-2026", "4-5-26"), ("1/1/2026", "2/3/2026"), ("2/3/0026", "3/4/2026"), ("5/6/2026", "0/5/2026"),
            ("3/4'26", "4/3'26", "2026-03-04"), ("13/1/'26", "2/3/2026")]
    for days in sets:
        text = beside(*days)
        out.append(one(text))
        for answer in (None, [MF], [DF], [MF, DF], [MF, MF], [DF, "x", {}, 1], ["x"], DF, [], {}):
            out.append(one(text, choose={"words": ["payee"], "dates": answer}))
        out.append(one(text, choose={"words": ["payee"]}))
        out.append(one(text, choose={"dates": [DF]}))
    # each file settles its own, and one answer reads them all
    files = {"a.qif": beside("2/3/2026", "13/5/2026"), "b.qif": beside("2/3/2026", "5/13/2026"),
             "c.qif": beside("6/7/2026"), "d.qif": beside("8/9/26")}
    out += [case(files), case(files, choose={"words": ["payee"], "dates": [DF]})]
    # a transfer's and a warned row's dates count too
    out.append(one(BANK + rec(d="13/1/2026", cat="[Savings]") + rec(d="2/3/2026")))
    out.append(one(BANK + rec(d="2/30/2026", cat="[Savings]") + rec(d="2/3/2026", t="")))
    return out


AMOUNTS = ["-40.00", "40", "+40", "-1,234.50", "1,234,567.89", "12,34", "1,2345", "1,234,567,890,123.45", ".5", "-.5",
           "5.", "-0.00", "0", "0.004", "0.005", "-0.005", "2.675", "2.665", "1.005", "-1.005", "0.0050000001",
           "123456789012345", "1234567890123456", "0.1234567890123", "0.123456789012", "1000000000000", "1000000000000.01",
           "-1000000000001", "999999999999999.999999999999", "$5", "5 ", " 5", "5-", "(5)", "--5", "+-5", "-", "+", ".",
           ",", "-.", "1..2", "1.2.3", "1,2,3", "1 000", "\u0661\u0662", "12,50", "-1.234,50", "1.234,5", "1.234.567",
           ",5", "5,", "1e3", "NaN", "Infinity", "", "?", "0,000", "00.10", "0000000000000000.1", "1,000,000,000,000",
           "1,000,000,000,000,000", "1234,567", "1,234,5678"]


def amounts():
    out = []
    for a in AMOUNTS:
        for other in ("-1.50", "-12,50", None):
            text = BANK + rec(t=a) + (rec(t=other, p="Lakeside Two") if other else "")
            out.append(one(text, choose={"words": ["lakeside"]}))
        out.append(one(BANK + rec(t=None, more=("U" + a,)), choose={"words": ["lakeside"]}))
        out.append(one(BANK + rec(t="", parts=[("Medical", None, a), ("Food", None, "-1.00")]), choose=CATS))
        out.append(one(BANK + rec(t="-9.00", parts=[("Medical", "m", a)]), choose=CATS))
    # what settles the mark: any value of the file, T, U or a part's
    for settle in ("T-3,25", "U-3,25", "SFood\n$-3,25", "T-3.25", "U-3.25", "SFood\n$-3.25", "T3,250", "T3,25x", "T,25",
                   "T3,", "T3,\u0662"):
        text = BANK + rec(t="-1.250") + rec(t=None, p="Lakeside B", more=(settle,))
        out.append(one(text, choose={"words": ["lakeside"]}))
        out.append(one(BANK + rec(t="-7,5") + rec(t=None, more=(settle,)), choose={"words": ["lakeside"]}))
    comma = BANK + rec(t="-1.250,00") + rec(t="1,5")
    point = BANK + rec(t="-1,250.00") + rec(t="1.5")
    out.append(case({"a.qif": comma, "b.qif": point}, choose={"words": ["lakeside"]}))
    # the total of parts, where T is not read
    for total in ("", "x", "0", "-5", "2000000000000"):
        parts = [("Medical", "a", "-2.00"), ("[Savings]", "b", "-100.00"), ("", "c", "-3.00"), ("Food", None, "5.00")]
        out += both(BANK + rec(t=total, parts=parts), CATS)
        blank = [("", "a", "-2.00"), ("", None, "2.00")]
        out += both(BANK + rec(t=total, parts=blank), ALL)
    out.append(one(BANK + rec(parts=[("Medical", None, "-1000000000000"), ("Medical", None, "1")]), choose=CATS))
    out.append(one(BANK + rec(parts=[("Medical", None, "-500000000000"), ("Food", None, "500000000000")]), choose=CATS))
    out.append(one(BANK + rec(parts=[("Medical", None, "-500000000000"), ("Food", None, "500000000000.01")]), choose=CATS))
    out.append(one(BANK + rec(parts=[("Medical", None, "-2000000000000"), ("[x]", None, "1")]), choose=CATS))
    out.append(one(BANK + rec(parts=[("[x]", None, "-2000000000000"), ("Medical", None, "-1")]), choose=CATS))
    # money in, mostly
    back = BANK + rec(t="40", cat="Medical") + rec(t="41", cat="Medical") + rec(t="-1", cat="Medical")
    out += both(back, CATS)
    out += both(BANK + rec(t="40", cat="Medical") + rec(t="-1", cat="Medical"), CATS)
    out += both(BANK + rec(t="40", cat="Medical"), CATS)
    return out


CATEGORIES = ["Medical", "Medical:Doctor", "Medical : Doctor/Family", "Medical:Doctor:Lee", "Medical/Class", "/Class",
              "Medical::Doctor", ":Medical:", "[Savings]", "[Savings]/Class", " [Savings]", "Savings]", "Health:",
              "a : : b", "Dental: ", "Pharmacy", "Vision", "Medical supplies", "Insurance premium", "x" * 119 + ":y",
              "x" * 118 + " :y", "x" * 119 + ":", "m\u200bed", "  ", "", ":", "/", "::/", "A" * 300, "a:" * 100]


def categories():
    out = []
    for c in CATEGORIES:
        text = BANK + rec(cat=c) + rec(cat="Medical:Pharmacy", p="Corner", t="-2")
        out.append(one(text))
        name = ":".join(x.strip() for x in c.split("/")[0].split(":") if x.strip())
        out.append(one(text, choose={"categories": [name, c]}))
        out.append(one(BANK + rec(parts=[(c, "first", "-1.00"), ("Medical", "second", "-2.00")]),
                       choose={"categories": [name, "Medical"]}))
    tree = BANK + "".join(rec(cat=c, t=f"-{i + 1}", p=f"P{i}") for i, c in enumerate(
        ["Medical", "Medical:Doctor", "Medical:Doctor:Lee", "Medical:Pharmacy", "Food:Out", "Food:Out"]))
    out.append(one(tree))
    for chosen in (["Medical"], ["Medical:Doctor"], ["Food"], ["Food:Out"], ["Medical:Doctor:Lee"], ["Doctor"], [], "Medical",
                   [1, None, "Food"], ["medical"]):
        out.append(one(tree, choose={"categories": chosen}))
    for choose in ({}, {"words": ["p1"]}, {"whole": ["pay.qif"]}, {"categories": None}, {"dates": [MF]}, "x", [], 0):
        out.append(one(tree, choose=choose))
    # parts: which are counted, their memos, and a sum of nothing
    split = [("Medical:Doctor", "visit", "-30.00"), ("Food", "lunch", "-5.00"), ("Medical:Pharmacy", "", "-10.00")]
    out += both(BANK + rec(m="whole", cat="Food", parts=split), {"categories": ["Medical"]})
    out.append(one(BANK + rec(m="whole", parts=split), choose={"categories": ["Medical:Pharmacy"]}))
    out.append(one(BANK + rec(parts=[("Medical", None, "-3"), ("Medical", None, "3")]), choose=CATS))
    out.append(one(BANK + rec(parts=[("Medical", "x", None)]), choose=CATS))
    out.append(one(BANK + rec(parts=[("[A]", "x", "-1"), ("[B]/c", None, "-2")]), choose=CATS))
    out.append(one(BANK + rec(cat="[A]", parts=[("Medical", None, "-2")]), choose=CATS))
    out.append(one(BANK + rec(cat="Medical", parts=[("", None, "-2")]), choose=CATS))
    out.append(one(BANK + rec(more=("Estray", "$-5")), choose=ALL))
    out.append(one(BANK + rec(parts=[("Medical", None, "-1")], more=("$-2", "Elast", "\u017fFood", "$-3")), choose=CATS))
    return out


def splits():
    out = []
    for n in (249, 250, 251, 252):
        parts = [("Medical", f"m{i}" if i < 3 else None, "-1.00") for i in range(n)]
        out.append(one(BANK + rec(parts=parts) + rec(cat="Medical", p="Other"), choose=CATS))
    # past the parts kept, the later lines change nothing, and the row says so
    parts = [("Medical", None, "-1.00")] * 251
    out.append(one(BANK + rec(parts=parts, cat="[x]"), choose=CATS))
    out.append(one(BANK + rec(d="x", parts=parts), choose=CATS))
    return out


NUMBERS = ["123456789", "12345678", "4111 - 1111 - 1111 - 1111", "000123454471", "99999", "9999", "Giro 1 2 3 4 5",
           "Card 4111-2222-3333-5678", "x\u200b123456789", "\u0661" * 9, "1234_5678_9"]


def accounts():
    out = []
    for name in NUMBERS + ["", "Giro", "a" * 200, "1" * 5000, "Bank " + "n" * 4200]:
        text = account(name) + BANK + rec(p=name, m=name, t="-1") + rec(p="", m=name, t="-2") + rec(p=None, n=name, t="-3")
        text += rec(parts=[("Medical", name, "-4")], t="-4")
        out += [one(text), one(text, choose={"whole": [], "words": ["lakeside", name[:40]]}),
                one(BANK + rec(m=name, cat="Medical") + text, choose=CATS)]
    for n in ("1042", "1234567890", "12345678901", "10a", "", " 7 ", "\u0661"):
        out.append(one(BANK + rec(n=n) + rec(n=n, m="memo"), choose={"words": ["lakeside"]}))
    # accounts of one label, and what an account record names
    two = (account("Card 000011110921") + BANK + rec(t="-1") + account("Card 999990921") + BANK + rec(t="-2")
           + account("Card 123450921") + BANK + rec(t="-3") + account("Card 000011110921") + BANK + rec(t="-4"))
    first = one(two)
    out += [first, one(two, choose={"whole": ["Card \u20260921 (2)"]}), one(two, choose={"whole": ["Card \u20260921"]})]
    # a label cut after a space, and one cut after a space to make room for its number
    for name in ("L" * 119 + " tail", "L" * 115 + " tail"):
        cut = account(name) + BANK + rec(t="-1") + account(name + "2") + BANK + rec(t="-2")
        shown = name[:120]
        for whole in (shown, shown.strip(), name[:116].strip() + " (2)", name[:116] + " (2)"):
            out.append(one(cut, choose={"whole": [whole]}))
    # the memos of the parts chosen, long and with what is not kept between them
    spaced = "a" + " " * 2000 + "b" + "\u200b" * 2000 + "c"
    out.append(one(BANK + rec(parts=[("Medical", spaced, "-1")] * 3 + [("Medical", "end", "-1")]), choose=CATS))
    long = account("L" * 130 + " 000011110921") + BANK + rec(t="-1") + account("L" * 130 + " 000022220921") + BANK + rec(t="-2")
    out.append(one(long, choose={"words": ["lakeside"]}))
    files = {"b.qif": account("Card 22220921") + "!Type:CCard\n" + rec(), "a.qif": account("Card 11110921") + BANK + rec()}
    out += [case(files), case(files, choose={"whole": ["Card \u20260921"]})]
    out += [case({"b.qif": BANK + rec(), "a.qif": BANK + rec(p="Other")}),
            case({"b.qif": BANK + rec(), "a.qif": BANK + rec(p="Other")}, choose={"whole": ["a.qif"]})]
    for text in (
        account("One") + account("Two") + BANK + rec(),
        account("One") + "!Account\nTBank\n^\n" + BANK + rec(),
        account("One") + "!Account\nN\n^\n" + BANK + rec(),
        account("One") + "!Account\nNTwo\n" + BANK + rec(),
        account("One") + "!Account\nNTwo\nNThree\n^\n" + BANK + rec(),
        "!Account\nNOne\n^\nNTwo\n^\n" + BANK + rec(),
        "!Option:AutoSwitch\n" + account("Listed") + "!Clear:AutoSwitch\n" + BANK + rec(),
        "!Option:AutoSwitch\n" + account("Listed") + BANK + rec() + account("Still") + BANK + rec(p="B"),
        account("Kept") + "!Option:AutoSwitch\n" + account("Listed") + "!Clear:AutoSwitch\n" + BANK + rec(),
        "!option : autoswitch\n" + account("Listed") + "! clear : autoswitch\n" + account("After") + BANK + rec(),
        account("One") + BANK + rec() + "!Type:Invst\n" + rec(p="inv") + "!Type:Cat\nNFood\n^\n" + BANK + rec(p="B"),
    ):
        out += [one(text), one(text, choose={"whole": ["One", "Two", "Three", "Kept", "After", "Still"]})]
    return out


def headers_and_lines():
    out = []
    body = rec()
    for head in ("!Type:Bank", "!type:cash", "!TYPE:CCard", "!Type:Oth A", "!Type:Oth L", "!Type Bank", "!TypeBank",
                 "!Type::Bank", "! T y p e : Bank", "!Type:Invst", "!Type:Memorized", "!Type:", "!Type:Bankx", "!Account",
                 "!Accounts", "!Option:AutoSwitch", "!Clear:AutoSwitch", "!Clear", "!Typ", "Type:Bank", "!", "!Type:Ban\u212a",
                 "  !Type:Bank  ", "\ufeff!Type:Bank", "\n\n!Type:Bank", "x\n!Type:Bank", "!Type:Bank\n!Foo:bar"):
        out.append(one(head + "\n" + body, choose=ALL))
        out.append(one(head + "\n" + body + BANK + body, choose=ALL))
    for text in ("", "\n\n", BANK, BANK + "^\n^\n", BANK + "\n \n", BANK + "Xjunk\n^\n", BANK + "D1/2/2026",
                 BANK + "D1/2/2026\nT-1\nPx\n", "D1\n^\n" + BANK + body, BANK + "d3/14/2026\nt-5\npLower\n^\n",
                 BANK + "D3/14/2026\nT-5\nP one\nP two \nM\n^\n", BANK + "  D3/14/2026\n\tT-5\n  ^ junk\n" + body,
                 BANK + "D3/14/2026\nT-5\n\u017fMedical\n$-5\n^\n", BANK + "\u00dfx\nD3/14/2026\nT-5\n^\n",
                 "!Type:Invst\n" + body):
        out.append(one(text, choose=ALL))
        out.append(one(text))
    out.append(one((BANK + body + rec(p="B")).replace("\n", "\r\n"), choose=ALL))
    out.append(one((BANK + body + rec(p="B")).replace("\n", "\r"), choose=ALL))
    # a line and a field longer than what is read of them
    long = lambda code, n: BANK + rec(p="Lakeside", more=(code + "9" * n,))
    for code in "DTUPMNLSE$":
        for n in (4095, 4096, 4097, 8191, 8192, 9000):
            if code in "DTU$" or n in (4097, 9000):
                out.append(one(long(code, n), choose=ALL))
    pad = lambda n: " " * n
    for n in (8185, 8186, 8187, 8188, 8192):
        out.append(one(BANK + rec(t=None, more=("T" + pad(n) + "-12345",)), choose=ALL))
        out.append(one(BANK + rec(p=None, more=("P" + pad(n) + "Lakeside",)), choose=ALL))
        out.append(one(BANK + rec(d=None, more=(pad(n) + "D3/14/2026",)), choose=ALL))
    out.append(one(BANK + rec(d="3/14/2026" + " " * 8200), choose=ALL))
    out.append(one("!Type:Bank" + " " * 9000 + "\n" + body, choose=ALL))
    out.append(one("!" + " " * 8200 + "Type:Bank\n" + body, choose=ALL))
    # the first 4,096 bytes are all that says a file is QIF
    for n in (4080, 4085, 4086, 4090, 4096, 5000):
        out.append(one("\n" * n + "!Type:Bank\n" + body, choose=ALL))
        out.append(one(" " * n + "!Type:Bank\n" + body, choose=ALL))
        out.append(one("!Type:Bank" + " " * n + "\n" + body, choose=ALL))
    return out


def files():
    out = []
    good = BANK + rec()
    out += [case({}), case({"a.txt": "hello"}), case({"a.txt": good}), case({"a.qif": ""}),
            case({"b.qif": good, "a.csv": "Date,Payee\n", "c.qif": "x"}), case({"b.qif": good, "a.qif": good}),
            case({"b.qif": good + rec(), "a.qif": good}, choose=ALL),
            case({"a.qif": good, "b.qif": good}, choose={"whole": ["a.qif", "b.qif"]}),
            case({"sub/a.qif": good}, choose={"whole": ["sub/a.qif"]}),
            case({"a.qif": BANK}), case({"a.qif": BANK, "b.csv": "x"}), case({"a.qif": BANK, "b.qif": good}),
            case({"x" * 150 + ".qif": good}, choose={"whole": ["x" * 120]})]
    text = BANK + rec(p="Dr. Ren\u00e9e \u20ac \u2019", cat="M\u00e9dical", t="-1") + rec(p="Stra\u00dfe", t="-2")
    choose = {"categories": ["M\u00e9dical"]}
    ok = (BANK + rec(p="Lab")).encode()
    raws = [text.encode("cp1252"), text.encode("utf-8-sig"), text.encode("utf-16"), b"\xfe\xff" + text.encode("utf-16-be"),
            text.encode("cp1252") + b"P\x81\x8d\n", text.encode("utf-16")[:-1], b"\xff\xfe" + good.encode("utf-16-le") + b"\x00\xd8",
            b"\xff\xfe" + good.encode("utf-16-le") + b"\x00\xd8A\x00", b"\xff\xfe\x00\xd8\n\x00" + good.encode("utf-16-le"),
            b"\xff\xfe" + ("!Account\n").encode("utf-16-le") + b"\x00", b"\xff\xfe", b"\x00\x01\x02", b"!Type:Bank\x00\n"]
    for raw in raws:
        out.append(case({"pay.qif": {"hex": raw.hex()}}, choose=choose))
        out.append(case({"a.qif": {"hex": raw.hex()}, "b.qif": {"hex": ok.hex()}}, choose={"whole": ["a.qif", "b.qif"]}))
    # UTF-16 broken in its first 4 KB is still told by its first line, whichever way round it is
    lone = b"\xd8\x00"
    out.append(case({"a.qif": {"hex": (b"\xfe\xff" + good.encode("utf-16-be") + lone).hex()}}))
    # and one whose header is on the line those 4 KB cut through a character is not
    header = "\n!Type:Bank"
    cut = header + " " * (2046 - len(header)) + "\U0001f600\n" + rec()
    out.append(case({"a.qif": {"hex": cut.encode("utf-16").hex()}}, choose=ALL))
    # lines ended by carriage returns alone
    only = "!Account\rNSavings\r^\r!Type:Bank\rD3/14/2026\rT-1\rPLakeside\r^\r"
    out.append(one(only, choose={"whole": ["Savings"]}))
    # a field longer than is kept on a line that is not: a date or an amount cut is unreadable
    pad = " " * 4100 + "x"
    out.append(one(BANK + rec(t="-5" + pad), choose=ALL))
    out.append(one(BANK + rec(d="3/14/2026" + pad), choose=ALL))
    out.append(one(BANK + rec(p="Lakeside" + pad), choose=ALL))
    # a split line past those kept changes no part, whatever it says of the decimal mark
    past = [("Medical", None, "-1")] * 250 + [("Medical", None, None)]
    text = BANK + rec(t="-1", parts=past, more=("$-3,5",)) + rec(t="-1,250", cat="Medical")
    out.append(one(text, choose=CATS))
    return out


def caps():
    out = []
    names = lambda n: "".join(f"LC{i}\nD1/13/2026\nT-1\n^\n" for i in range(n))
    for n in (5000, 5001):
        out.append(one(BANK + names(n), choose={"categories": ["C1"]}))
    levels = ":".join(f"a{i}" for i in range(20))
    out.append(one(BANK + "".join(rec(cat=f"R{i}:{levels}") for i in range(250))))
    # what is offered: the first 500, and how many more
    out.append(one(BANK + "".join(rec(cat=f"Cat {i:03d}") for i in range(505))))
    many = "".join(account(f"Acct {i:03d}") + BANK + rec() for i in range(503))
    out.append(one(many))
    return out


PAYEES = ["Lakeside Clinic", "Corner Pharmacy", "Harbor Market", "Dr 123456789", "", "Dental Co", "LAKESIDE CLINIC"]
MEMOS = ["", "", "Copay", "card 4111 1111 1111 1111", "Rx refill", "Insurance premium", "glasses"]
CHOSEN = ["Medical", "Medical:Pharmacy", "Food", "Dental", "[Savings]", "", "Medical:Doctor/Family"]
GOOD_DATES = ["1/5'26", "1/ 5'26", "05/01/2026", "13/1/2026", "1/13/2026", "2/3/2026", "2026-01-05", "2.3.2026"]
BAD_DATES = ["", "2/30/2026", "January", "0/0/2026", "1/2/0026"]
GOOD_AMOUNTS = ["-40.00", "-40", "40", "-25.50", "-1,250.00", "-12,50", "1.250", "-0.005", "0"]
BAD_AMOUNTS = ["", "abc", "1e13", "2000000000000"]


def made(chance):
    """A made upload of one to three files"""
    odd = chance.choice([0.0, 0.03, 0.2])
    pick = lambda usual, strange: chance.choice(strange if chance.random() < odd else usual)
    with_cats = chance.random() < 0.6
    cat = lambda: chance.choice(CHOSEN) if with_cats else chance.choice(["", "", "[Savings]"])

    def record():
        parts = []
        if chance.random() < 0.2:
            parts = [(cat(), chance.choice(MEMOS), pick(GOOD_AMOUNTS, BAD_AMOUNTS)) for _ in range(chance.randrange(1, 4))]
        return rec(d=pick(GOOD_DATES, BAD_DATES), t=pick(GOOD_AMOUNTS, BAD_AMOUNTS), p=chance.choice(PAYEES),
                   m=chance.choice(MEMOS), n=chance.choice([None, None, "1042"]), cat=cat() or None, parts=parts)

    pool = [record() for _ in range(chance.choice([1, 2, 3, 5]))]
    files = {}
    for rel in chance.sample(["a.qif", "b.qif", "c.qif"], chance.choice([1, 1, 2, 3])):
        text = ""
        for _ in range(chance.choice([1, 1, 2, 3])):
            if chance.random() < 0.5:
                text += account(chance.choice(["Checking", "HSA card 99990921", "Visa 000041114111", "Checking"]))
            text += chance.choice([BANK, "!Type:CCard\n", "!Type:Cash\n"])
            text += "".join(chance.choice(pool) if chance.random() < 0.5 else record()
                            for _ in range(chance.randrange(1, 5)))
        files[rel] = text
    labels = ["Checking", "HSA card \u20260921", "Visa \u20264111", "a.qif", "b.qif"]
    choose = None
    if chance.random() < 0.75:
        if with_cats:
            choose = {"categories": chance.sample(["Medical", "Medical:Pharmacy", "Food", "Dental"], chance.randrange(4))}
        else:
            choose = {"whole": chance.sample(labels, chance.randrange(3)),
                      "words": chance.sample(["clinic", "pharm", "harbor", "dr", "rx"], chance.randrange(3))}
        if chance.random() < 0.5:
            choose["dates"] = [chance.choice([MF, DF])]
    return case(files, choose, chance.choice([[], [], ["clinic", "market", "Harbor"]]))


def kind_of(w, common):
    if isinstance(w, common.NotRead):
        return ["notread", str(w), w.file]
    return ["check" if isinstance(w, common.Check) else "plain", str(w)]


def dumped(v):
    return json.dumps(v, separators=(",", ":"))


def parsed(module, common, choose, hints, files):
    """What the importer says of an upload"""
    with tempfile.TemporaryDirectory() as work:
        paths = {}
        for rel, text in files.items():
            paths[rel] = os.path.join(work, rel)
            os.makedirs(os.path.dirname(paths[rel]), exist_ok=True)
            with open(paths[rel], "wb") as f:   # bytes that are no UTF-8 are written as {"hex": ...}
                f.write(bytes.fromhex(text["hex"]) if isinstance(text, dict) else text.encode("utf-8"))
        score = module.detect(paths)
        try:
            with common.reading_heard() as reading:
                out = module.parse(paths, choose, hints)
            said = {"data": dumped(out["data"]), "warnings": [kind_of(w, common) for w in out["warnings"]],
                    "took": sorted(reading.read)}
            for part in ("choices", "choice"):
                if part in out:
                    said[part] = dumped(out[part])
        except ValueError as e:
            said = {"refused": str(e).replace(work + os.sep, "")}
        except Exception:   # weakened: what Python fails on with no words is recorded as that
            said = "crash"
        return [score, said]


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import common, payments_qif
    chance = random.Random("payments-qif")
    uploads = (fixtures() + dates() + amounts() + categories() + splits() + accounts() + headers_and_lines() + files()
               + caps() + [made(chance) for _ in range(600)])
    return ["\t".join(("qif", json.dumps(args), json.dumps(parsed(payments_qif, common, *args)))) for args in uploads]
