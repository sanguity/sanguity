"""payments_ofx: a name, its arguments as a JSON list, then what 0.4.2's OFX and QFX importer gives, every file made up.
A file is its text (written as UTF-8) or {"hex": its bytes}.

  ofx   [choice or null, hints, account key or null, {file: content}]: detect's score, then the parse: the data, choices
        and choice as json.dumps writes them, the warnings [kind, text, file] and the files taken; or the refusal's words
  read  [content, "sgml" or "xml", room]: the statements _ofx.statements gives of a file named s.ofx; or the refusal's
        words; or "too many" past the room
  kind  [name, content]: _ofx.kind of a file's first bytes"""
import json, os, random, sys, tempfile

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-ofx")

KEY, OTHER_KEY = "0123456789abcdef" * 4, "f" * 64
HEADER = "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nENCODING:USASCII\nCHARSET:1252\n\n"
XML = '<?xml version="1.0" encoding="UTF-8"?>\n<?OFX OFXHEADER="200" VERSION="211"?>\n'
RECORDED = (("sgml-102", "statement.ofx"), ("xml-211", "statement.ofx"), ("qfx", "statement.qfx"),
            ("no-fitid", "statement.ofx"))


def hexed(raw):
    return {"hex": raw.hex()}


def raw_of(content):
    return bytes.fromhex(content["hex"]) if isinstance(content, dict) else content.encode("utf-8")


def leaf(name, value, xml):
    return f"<{name}>{value}</{name}>\n" if xml else f"<{name}>{value}\n"


def txn(xml=False, **fields):
    """One transaction; a field given None is left out. payee and cursym go in their own parts"""
    f = {"trntype": "DEBIT", "dtposted": "20261001", "trnamt": "-40.00", "fitid": "1", "name": "Lakeside Clinic"}
    f.update(fields)
    payee, cursym = f.pop("payee", None), f.pop("cursym", None)
    out = "".join(leaf(k.upper(), v, xml) for k, v in f.items() if v is not None)
    if payee is not None:
        out += "<PAYEE>\n" + leaf("NAME", payee, xml) + "</PAYEE>\n"
    if cursym is not None:
        out += "<CURRENCY>\n" + leaf("CURSYM", cursym, xml) + "</CURRENCY>\n"
    return "<STMTTRN>\n" + out + "</STMTTRN>\n"


def statement(rows, xml=False, bank="999999999", acct="000123454471", type="CHECKING", cur="USD", card=False):
    out = leaf("CURDEF", cur, xml) if cur is not None else ""
    if card:
        out = "<CCSTMTRS>\n" + out + "<CCACCTFROM>\n" + leaf("ACCTID", acct, xml) + "</CCACCTFROM>\n"
    else:
        out = ("<STMTRS>\n" + out + "<BANKACCTFROM>\n" + leaf("BANKID", bank, xml) + leaf("ACCTID", acct, xml)
               + leaf("ACCTTYPE", type, xml) + "</BANKACCTFROM>\n")
    return out + "<BANKTRANLIST>\n" + "".join(rows) + "</BANKTRANLIST>\n" + ("</CCSTMTRS>\n" if card else "</STMTRS>\n")


def document(statements, xml=False):
    return (XML if xml else HEADER) + "<OFX>\n" + "".join(statements) + "</OFX>\n"


def case(files, choose=None, hints=(), key=KEY):
    return [choose, list(hints), key, files]


def one(rows, xml=False, **kw):
    case_kw = {k: kw.pop(k) for k in ("choose", "hints", "key") if k in kw}
    return case({"s.ofx": document([statement(rows, xml, **kw)], xml)}, **case_kw)


def recorded(lookup):
    """The four recorded exports: a first read, and reads with accounts, words and codes chosen"""
    out = []
    mine = lookup(KEY, "999999999", "000123454471")
    for folder, name in RECORDED:
        with open(os.path.join(FIXTURES, folder, name), "rb") as f:
            files = {name: hexed(f.read())}
        for choose in (None, {"whole": [], "codes": True, "words": ["clinic", "dental", "pharmacy"]},
                       {"whole": [mine], "codes": False, "words": []}, {"whole": [], "codes": True, "words": []}):
            out.append(case(files, choose, ["lakeside"]))
    return out


def chosen():
    return {"words": ["clinic"]}


def amounts_and_dates():
    out = []
    for amount in ("-40", "-40.005", "-40.0049", "40.005", "-2.675", "-,5", "-.5", "-5.", "+5", "-5,25", "-1,250.00",
                   "-0", "0.00", "-0.004", "0.005", "", " ", "abc", "1e3", "--1", "$5", "-1 0", "-9999999999999",
                   "-99999999999999", "-1000000000000", "-1000000000000.01", "-1000000000000.004",
                   "-0.123456789012", "-0.1234567890123", "-\u0664", "\u00a0-7\u00a0", ".", "-", "-1.5.5"):
        out.append(one([txn(trnamt=amount)], choose=chosen()))
    for day in ("20261001", "2026-10-01", "20261001120000[-5:EST]", "20260230", "20261301", "2026-02-30", "20260001",
                "", "soon", "2026100", "202610", " 20261001", "\u0662\u0660\u0662\u06661001", "2026-1-1"):
        out.append(one([txn(dtposted=day), txn(fitid="2", dtposted="20260105")], choose=chosen()))
        out.append(one([txn(dtposted=day, trnamt="x")], choose=chosen()))
    out.append(one([txn(dtposted="20260230", fitid=str(n)) for n in range(3)] + [txn(dtposted="20260229", fitid="4")],
                   choose=chosen()))
    out.append(one([txn(dtposted="20260230")]))
    # the rows left out, said by file and place, the first five of each kind
    bad = [txn(dtposted="x", fitid=str(n)) for n in range(7)] + [txn(trnamt="x", fitid="z")] * 2
    out.append(case({"b.ofx": document([statement(bad[:4])]), "a.ofx": document([statement(bad[4:]), statement(bad[:3])])}))
    return out


def spaced_values():
    """A value a reference puts spaces into, and a currency a row alone names"""
    out = []
    pad = lambda v: "&#32;" + v + "&#160;"
    rows = [txn(trnamt=pad("-40")), txn(fitid="2", name="Harbor", sic=pad("5912")), txn(fitid="3", trntype=pad("xfer")),
            txn(fitid="4", cursym=pad("usd"))]
    for acct, bank, kind, cur in ((pad("000123454471"), pad("999999999"), pad("savings"), pad("usd")),
                                  ("000123454471", "999999999", "SAVINGS", "USD")):
        out.append(one(rows, acct=acct, bank=bank, type=kind, cur=cur, choose={"words": ["clinic"]}))
        out.append(one(rows, acct=acct, bank=bank, type=kind, cur=cur))
    both = document([statement([txn(cursym="EUR")], cur=None), statement([txn(fitid="2", name="Rent")], cur="EUR")])
    out.append(case({"s.ofx": both}, chosen()))
    return out


def empty_first():
    """A field given twice, the first time with nothing: the first is the one read"""
    return [one([txn().replace(f"<{name}>", f"<{name}>\n<{name}>"), txn(fitid="2")], choose={"words": ["clinic"]})
            for name in ("TRNAMT", "DTPOSTED", "FITID")]


def kinds_and_currencies():
    out = []
    for kind in ("XFER", "xfer", " Xfer ", "INT", "DIV", "FEE", "SRVCHG", "DEBIT", "POS", "", None, "CREDIT"):
        out.append(one([txn(trntype=kind), txn(trntype=kind, fitid="2", trnamt="15")], choose=chosen()))
    for cur, sym in ((None, None), (None, "USD"), ("USD", "usd"), ("USD", "EUR"), ("EUR", None), ("", "EUR"),
                     (" gbp ", "GBP"), ("Euro", None), ("zzzz", "zzzz"), ("USD", "")):
        out.append(one([txn(cursym=sym), txn(cursym=None, fitid="2")], cur=cur, choose=chosen()))
    # the currency most rows are under, a tie to the code that sorts first
    for first, second in (("USD", "EUR"), ("EUR", "USD"), ("GBP", "CHF")):
        for more in (1, 2):
            files = document([statement([txn()], cur=first), statement([txn(fitid=str(n)) for n in range(more)], cur=second)])
            out.append(case({"s.ofx": files}, chosen()))
    out.append(case({"a.ofx": document([statement([txn()], cur="EUR")]),
                     "b.ofx": document([statement([txn(), txn(fitid="2")], cur="JPY")])}, chosen()))
    return out


def texts():
    out = []
    long = "4111 - 1111 - 1111 - 1111"
    for name, payee, memo, check in (
            ("Lakeside Clinic", None, "Copay", None), (None, "Northfield Dental", "Crown", None),
            ("", "Northfield Dental", None, None), (None, None, "Lakeside clinic visit", None),
            ("", "", "", None), ("Clinic " + long, None, "ref 000123454471", None), (None, None, long + " clinic", None),
            ("Clinic", None, "", "1042"), ("Clinic", None, None, long), ("Clinic", None, "x", "1042"),
            ("Clinic", None, None, ""), ("Lab &amp; Clinic &#233; &nbsp; &#0; &#xD800; &#x41;&amp;lt; &", None, "m" * 600, None),
            ("A\u200bB   C  clinic", None, None, None), ("Clinic " + "n" * 300, None, None, None)):
        row = txn(name=name, payee=payee, memo=memo, checknum=check)
        out.append(one([row, row.replace("<FITID>1", "<FITID>")], choose=chosen()))
        out.append(one([row], key=None, choose=chosen()))
    return out


def accounts_and_keys():
    out = []
    rows = [txn(), txn(fitid="2", trnamt="15")]
    for acct in ("000123454471", "12345678", "1234567", "ab-12 34cd567", "\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668",
                 "", "  000123454471  "):
        for type in ("CHECKING", "savings", " MoneyMrkt ", "CREDITLINE", "CD", "CARD", "other", ""):
            if type != "CHECKING" and acct != "000123454471":
                continue
            out.append(one(rows, acct=acct, type=type, choose={"words": ["clinic"]}))
    out.append(one(rows, card=True, type="x", choose=chosen()))
    # a second account of one label, the same account again, and one of no label of its own
    three = document([statement(rows), statement(rows, bank="1", acct="999954471"), statement(rows),
                      statement(rows, bank="2", acct="999954471"), statement(rows, card=True, acct="999954471")])
    mine = {"whole": [], "words": ["clinic"]}
    for key in (KEY, None, "", KEY.upper(), KEY[:63], KEY + "0", "g" * 64, OTHER_KEY):
        out.append(case({"s.ofx": three}, None, key=key))
        out.append(case({"s.ofx": three}, mine, key=key))
    # the same ids in another file, ids that differ in case, no id, and an id over two accounts
    twice = [txn(fitid="AbC"), txn(fitid="abc"), txn(fitid="\u0130"), txn(fitid="i\u0307"), txn(fitid=None), txn(fitid=None),
             txn(fitid=""), txn(fitid="x", trnamt="bad"), txn(fitid="x")]
    for key in (KEY, None):
        out.append(case({"a.ofx": document([statement(twice)]), "b.ofx": document([statement(twice)])}, chosen(), key=key))
        out.append(case({"s.ofx": document([statement(twice), statement(twice, acct="5555555555")])}, chosen(), key=key))
    return out


def choosing(lookup):
    out = []
    mine, card = lookup(KEY, "999999999", "000123454471"), lookup(KEY, "", "4111222233334444")
    rows = [txn(), txn(fitid="2", name="Harbor Market"), txn(fitid="3", name="Harbor Market", sic="5912"),
            txn(fitid="4", name="Harbor Market", sic=" 8011 ", trnamt="12"), txn(fitid="5", name="Acme", trnamt="300"),
            txn(fitid="6", name="Lakeside Clinic", trnamt="15", memo="Refund"), txn(fitid="7", sic="1234", name="Rent"),
            txn(fitid="8", trntype="XFER"), txn(fitid="9", trntype="FEE"), txn(fitid="10", cursym="EUR"), txn()]
    files = {"s.ofx": document([statement(rows), statement([txn(fitid="a"), txn(fitid="b", trnamt="9")], card=True,
                                                          acct="4111222233334444")])}
    labels = [f"{mine} Checking …4471", f"{card} Card …4444", "0123456789abcdef Savings …1111", "short x",
              "0123456789abcde0 ", "0123456789abcde1xLabel", "0123456789abcde2 first", "0123456789abcde2 second", 5]
    whole = [mine, card, "0123456789abcdef", "0123456789abcde0", "0123456789abcde1", "0123456789abcde2", "nope", 7, mine]
    for choose in (None, {}, {"whole": [mine]}, {"whole": [card]}, {"whole": [mine, card], "words": ["harbor"]},
                   {"codes": False}, {"codes": True}, {"codes": 1}, {"words": ["harbor", "REFUND", "", "!!", 4]},
                   {"words": ["clinic"]}, {"words": ["linic"]}, {"words": None}, {"whole": "x"},
                   {"whole": whole, "labels": labels}, {"labels": labels, "codes": False},
                   {"whole": [], "labels": "x", "other": 3}, {"labels": labels, "whole": whole, "codes": True}):
        for key in (KEY, None):
            out.append(case(files, choose, ["Harbor", "harbor market", "zz", "", "x" * 50], key))
    # words counted in the masked payee and memo, and the accounts offered by how many rows they paid
    out.append(one([txn(name="Acme 123456789", memo="ref 000012345678")], hints=["123", "5678", "6789"]))
    out.append(one([txn(name="Acme 123456789", memo="ref 000012345678")], choose={"words": ["123", "0000"]}))
    many = [statement([txn(fitid=str(n)) for n in range(i % 3 + 1)], acct=f"{i:012d}") for i in range(505)]
    out.append(case({"s.ofx": document(many)}))
    # payments in order of day, payee and amount
    order = [txn(fitid=str(n), dtposted=d, name=p, trnamt=a) for n, (d, p, a) in enumerate(
        (("20261002", "b", "-1"), ("20261001", "B", "-2"), ("20261001", "a", "-9"), ("20261001", "a", "-3"),
         ("20261001", "A", "-3"), ("20261001", "\u00c9", "-1")))]
    out.append(one(order, choose={"words": ["a", "b", "\u00e9"]}))
    # mostly money in, and a currency that isn't dollars
    for n, m in ((2, 0), (2, 1), (2, 2), (3, 2), (1, 0)):
        mixed = [txn(fitid=f"i{i}", trnamt="5") for i in range(n)] + [txn(fitid=f"o{i}") for i in range(m)]
        out.append(one(mixed, cur="EUR", choose=chosen()))
    return out


def shapes():
    """What either form allows: aggregates left open or closed again, fields out of place, files beside others"""
    out = []
    t = txn()
    body = statement([t])
    odd = [
        body.replace("</STMTTRN>\n", ""), body.replace("</STMTTRN>\n", "") + statement([t], acct="7"),
        statement([t, "<STMTTRN>\n<TRNAMT>-1\n<DTPOSTED>20261001\n"]), body.replace("<BANKTRANLIST>\n", ""),
        "</STMTTRN></BANKTRANLIST>" + body + "</STMTRS></OFX>", body.replace("<STMTRS>", ""), t,
        "<BANKTRANLIST>" + t + "</BANKTRANLIST>", "<STMTRS><CCSTMTRS>" + body, body.replace("<BANKTRANLIST>", "<BANKTRANLIST><CCSTMTRS>"),
        body.replace("<TRNAMT>-40.00\n", "<TRNAMT>-40.00\n<TRNAMT>-99\n<NAME>second\n"),
        body.replace("<ACCTID>000123454471\n", "<ACCTID>\n<ACCTID>11112222\n<ACCTID>33334444\n"),
        body.replace("<CURDEF>USD\n", "<CURDEF>\n<CURDEF>EUR\n<CURDEF>USD\n"),
        body.replace("<NAME>Lakeside Clinic\n", "<NAME>\n<PAYEE><NAME>Payee One</PAYEE><PAYEE><NAME>Two</PAYEE>\n"),
        body.replace("<TRNAMT>-40.00\n", "<FOO><TRNAMT>-40.00\n</FOO>"),
        body.replace("<TRNAMT>", "<BANKACCTTO><ACCTID>8</BANKACCTTO><ORIGCURRENCY><CURSYM>EUR</ORIGCURRENCY><TRNAMT>"),
        statement([]) + statement([], card=True),
    ]
    for text in odd:
        out.append(case({"s.ofx": HEADER + "<OFX>\n" + text}, chosen()))
    good = document([body])
    xml = document([statement([txn(True)], True)], True)
    for files in ({}, {"a.csv": "x,y\n"}, {"a.csv": good}, {"b.txt": "x\n", "a.ofx": good, "c.pdf": "%PDF"},
                  {"z.qbo": good, "a.QFX": xml}, {"s.ofx": "x" * 5000 + "<OFX>\n" + body},
                  {"s.dat": "x" * 5000 + "<OFX>\n" + body}, {"sub/b.ofx": good, "sub.ofx": xml, "a/z.ofx": good},
                  {"s.ofx": HEADER}, {"s.ofx": HEADER + "<OFX></OFX>"}):
        out.append(case(files))
    return out


def reads():
    """Files read into statements: either form's limits, encodings, entities and words of refusal"""
    out = []

    def add(content, how="sgml", room=100):
        out.append([content, how, room])

    row = txn(True, memo="M")
    body = statement([row], True)
    head = XML + "<OFX>"
    for name in ("Caf&#233; &amp; &lt;&gt;&quot;&apos; &#x00e9; &#xE9;", "&nbsp; &e; &amp &amp;lt; & ; && &;", "&#0;x&#xD800;&#1114112;&#1114111;y",
                 "&#00000065;&#x0000041;&#0000065;&#x000041;&#1234567;&#12345678;&#x123456;&#x1234567;&#X41;&#;&#x;&#-1;&# 1;&AMP;&#xg;", "  spaced \t ", "\u00a0\u2028x\u3000",
                 "a" * 4095 + "bcd", "a" * 4090 + "&amp;amp;", " " * 4090 + "endless tail", "\u00e9" * 4100):
        add(document([statement([txn(name=name)])]))
        if "&" not in name:
            add(document([statement([txn(True, name=name)], True)], True), "xml")
    for ref in ("&amp;", "&lt;&gt;&quot;&apos;", "&#233;&#x1F600;", "&nbsp;", "&#0;", "&#xD800;", "<![CDATA[a <b> &amp;]]>",
                "a<!-- c -->b<?pi?>c", "a<B/>b", "a<B>x</B> y ", "line\r\nline\rline"):
        add(head + body.replace("Lakeside Clinic", ref) + "</OFX>", "xml")
    # tags as SGML takes them
    for tag in ("<name>low</name>", "< NAME>spaced", "<NAME >trailing", "<NAME/>self", "<N.A_M3>x", "<1NAME>x", "<!NAME>x",
                "<?NAME?>x", "<" + "N" * 32 + ">x", "<" + "N" * 33 + ">x", "<" + "N" * 41 + ">x", "<NAME attr=1>x",
                "<NAME>a>b<MEMO>m", "<<NAME>x", "<NAME<MEMO>m", "<NAME>x<", "<NAME>x<MEMO", "<\u00d1AME>x", "<NAME>", "</NAME>x",
                "<NAME>\n\n  over\nlines  \n"):
        add(HEADER + "<OFX><STMTRS><BANKTRANLIST><STMTTRN>" + tag)
    for tag in ("<n:name xmlns:n='u'>ns</n:name>", "<name>low</name>", "<\u0131NTU>x</\u0131NTU><S\u0131C>5912</S\u0131C>",
                "<NAME a='1' b='&amp;'>attrs</NAME>", "<NAME><PAYEE><NAME>inner</NAME></PAYEE>after</NAME>",
                "<STMTTRN><NAME>nested</NAME></STMTTRN>"):
        add(head + body.replace("<NAME>Lakeside Clinic</NAME>", tag) + "</OFX>", "xml")
    add(head + body.replace("STMTRS", "stmtrs").replace("<STMTTRN>", "<StmtTrn xmlns='urn:x'>").replace("</STMTTRN>", "</StmtTrn>") + "</OFX>", "xml")
    # what isn't well-formed, and what is declared
    for text in (head + body, head + body + "</OFX><x/>", head + "<A></B>", head + "&e;</OFX>", head + "<a x='1' x='2'/>",
                 "", XML, "<?xml version='1.0'?><n:a/>", head + "\x01</OFX>", head + "<A>" * 63 + "</A>" * 63 + "</OFX>",
                 head + "<A>" * 64 + "</A>" * 64 + "</OFX>", head + "<A>" * 64, head + "<A>" * 63 + "<"):
        add(text, "xml")
    for declared in ("<!DOCTYPE OFX>", "<!DOCTYPE OFX [<!ENTITY e 'x'>]>", "<!DOCTYPE OFX SYSTEM 'x.dtd'>", "<!DOCTYPE"):
        add('<?xml version="1.0"?>' + declared + "<OFX/>", "xml")
        add('<?xml version="1.0"?>' + declared + "<OFX>" + "=" * 3, "xml")
    plain = "<OFX>" + statement([txn(True, name="Caf\u00e9")], True) + "</OFX>"
    for encoding, codec in (("UTF-8", "utf-8"), ("ISO-8859-1", "latin-1"), ("windows-1252", "cp1252"), ("US-ASCII", "latin-1"),
                            ("UTF-16", "utf-16"), ("EUC-JP", "latin-1"), ("nonsense", "latin-1"), ("rot13", "latin-1"),
                            ("utf-32", "latin-1"), ("cp437", "cp437"), ("koi8-r", "latin-1"), ("shift_jis", "latin-1")):
        add(hexed(f'<?xml version="1.0" encoding="{encoding}"?>{plain}'.encode(codec)), "xml")
    xml = (XML + plain).encode()
    for raw in (b"\xef\xbb\xbf" + xml, b"  \r\n\t\x0b\x0c\x1c\x85\xa0" + xml, b"\xef\xbb\xbf \n" + xml, b" \xef\xbb\xbf" + xml,
                plain.encode("utf-16"), b"\xfe\xff" + plain.encode("utf-16-be"), plain.encode("utf-16-le"),
                b" " + plain.encode("utf-16"), xml[:-9]):
        add(hexed(raw), "xml")
    # an OFX 1 file's encoding, by its mark and header
    name = "Caf\u00e9 \u20ac \u201cx\u201d"
    sgml = "<OFX>" + statement([txn(name=name)])
    for header in ("", "ENCODING:UTF-8\n", "ENCODING:UNICODE\r\n", "ENCODING:USASCII\nCHARSET:1252\n", "CHARSET:1252\n",
                   "CHARSET:ISO-8859-1\n", "encoding:utf-8\n", " ENCODING:UTF-8 x\n", "ENCODING :UTF-8\n", "ENCODING:\nENCODING:UTF-8\n",
                   "XENCODING:UTF-8\n", "A:1\rCHARSET:1252\x0bB:2\n", "A:1\x85ENCODING:UTF-8\n", "ENCODING:UTF-8\xa0x\n",
                   "ENCODING:UTF-8<\n", "<\nENCODING:UTF-8\n", "A:" + "x" * 4090 + "\nENCODING:UTF-8\n"):
        for codec in ("utf-8", "cp1252"):
            add(hexed(header.encode("latin-1") + sgml.encode(codec)))
    add(hexed(b"CHARSET:1252\n" + sgml.encode("cp1252").replace(b"x", b"\x81\x8d\x8f\x90\x9d")))
    for raw in (b"\xef\xbb\xbf" + sgml.encode(), b"\xef\xbb\xbf" + sgml.encode("cp1252"), sgml.encode("utf-16"),
                b"\xfe\xff" + sgml.encode("utf-16-be"), sgml.encode("utf-16") + b"\x00",
                sgml.encode("utf-16") + b"\x00\xd8", sgml.encode("utf-16") + b"\x00\xd8\x00",
                sgml.encode("utf-16") + b"\x00\xdc\x00", sgml.encode("utf-16") + b"\x00\xd8a\x00"):
        add(hexed(raw))
    # a value is trimmed and then its references are read, so a space written as one stays
    for fields in ({"memo": "&#32;", "checknum": "1042"}, {"name": "&#32;", "payee": "Clinic", "memo": "Copay"},
                   {"fitid": "&#32;"}):
        add(document([statement([txn(**fields)])]))
    cut = "<OFX><STMTRS><BANKTRANLIST><STMTTRN><NAME>x".encode("utf-16")
    for tail in (b"\x00", b"\x00\xd8", b"\x00\xd8\x00", b"\x00\xdc\x00", b"\x00\xd8a\x00"):
        add(hexed(cut + tail))
    # the room for rows
    three = [txn(fitid=str(n)) for n in range(3)]
    for room in (0, 2, 3):
        add(document([statement(three)]), "sgml", room)
        add(document([statement(three, True)], True), "xml", room)
    add(document([statement(three[:2]), statement(three[:1])]), "sgml", 2)
    return out


def kinds():
    out = []
    marks = ["OFXHEADER:100\n<OFX>", "<?OFX x?>", "<OFX>", "OFXHEADER:", "<ofx>", "<?xml version='1.0'?><OFX>",
             "<?OFX?><OFX>", "  \n <?xml?><OFX>", "\u00ef\u00bb\u00bf<?xml?><OFX>", "<?XML?><OFX>", "x<?xml?><OFX>", ""]
    for text in marks:
        for name in ("a.ofx", "a.dat"):
            for raw in (text.encode("latin-1"), b"\xef\xbb\xbf" + text.encode("latin-1"), text.encode("utf-16"),
                        b"\xfe\xff" + text.encode("utf-16-be"), b" \x85\xa0\x1c" + text.encode("latin-1")):
                out.append([name, hexed(raw)])
    for name in ("a.OFX", "a.qfx", "a.Qbo", "a.ofx.txt", "ofx", "a.qif"):
        for at in (4090, 4091, 4096, 60000):
            out.append([name, " " * at + "<OFX>"])
            out.append([name, hexed((" " * at + "<OFX>").encode("utf-16"))])
    return out


PAYEES = ["Lakeside Clinic", "Corner Pharmacy", "Harbor Market", "Northfield Dental", "Clinic 123456789", "", "  ", "lab"]
MEMOS = ["", "Copay", "Refund", "card 4111 1111 1111 1111", "Prescription", "Premium"]


def made(chance, lookup):
    """A made upload of one to three statements' files"""
    files = {}
    xml = chance.random() < 0.4
    odd = lambda usual, strange: chance.choice(strange) if chance.random() < 0.08 else chance.choice(usual)
    accounts = [("999999999", "000123454471"), ("999999999", "000999914471"), ("1", "55554471"), ("", "4111222233334444")]
    for rel in chance.sample(["a.ofx", "b.qfx", "c.ofx"], chance.choice([1, 1, 2, 3])):
        statements = []
        for _ in range(chance.choice([1, 1, 2])):
            bank, acct = chance.choice(accounts)
            rows = []
            for _ in range(chance.choice([1, 2, 3, 5, 9])):
                rows.append(txn(xml, trntype=odd(["DEBIT", "POS", "CHECK", "CREDIT"], ["XFER", "FEE", "INT"]),
                                dtposted=odd(["20261001", "20261002", "20261101120000"], ["20260230", "", "x"]),
                                trnamt=odd(["-40.00", "-12.5", "15", "-1250.00", "-0.015"], ["0", "x", "", "1e13"]),
                                fitid=odd([str(n) for n in range(8)], ["", None]), name=chance.choice(PAYEES + [None]),
                                memo=chance.choice(MEMOS + [None]), sic=chance.choice([None, None, "8011", "5912", "5411"]),
                                checknum=chance.choice([None, None, "1042"]),
                                payee=chance.choice([None, None, None, "Payee Clinic"]),
                                cursym=chance.choice([None] * 8 + ["EUR", "USD"])))
            card = bank == ""
            statements.append(statement(rows, xml, bank=bank, acct=acct, cur=odd(["USD"], ["EUR", None]), card=card,
                                        type=chance.choice(["CHECKING", "SAVINGS"])))
        files[rel] = document(statements, xml)
    mine = [lookup(KEY, *a) for a in accounts]
    choose = chance.choice([None, {"whole": chance.sample(mine, chance.randrange(3)), "codes": chance.random() < 0.7,
                                   "words": chance.sample(["clinic", "pharmacy", "harbor", "lab", "refund", "4471"],
                                                          chance.randrange(3))}])
    return case(files, choose, chance.choice([[], ["market", "dental"]]), chance.choice([KEY, KEY, None]))


def dumped(v):
    return json.dumps(v, separators=(",", ":"))


def kind_of(w, common):
    if isinstance(w, common.NotRead):
        return ["notread", str(w), w.file]
    return ["check" if isinstance(w, common.Check) else "plain", str(w)]


def parsed(module, common, choose, hints, key, files):
    """What the importer says of an upload"""
    with tempfile.TemporaryDirectory() as work:
        paths = {}
        for rel, content in files.items():
            paths[rel] = os.path.join(work, rel)
            os.makedirs(os.path.dirname(paths[rel]), exist_ok=True)
            with open(paths[rel], "wb") as f:
                f.write(raw_of(content))
        score = module.detect(paths)
        try:
            with common.reading_heard() as reading:
                out = module.parse(paths, choose, tuple(hints), key)
        except ValueError as e:
            return [score, {"refused": str(e)}]
        said = {"data": dumped(out["data"]), "warnings": [kind_of(w, common) for w in out["warnings"]],
                "took": sorted(reading.read)}
        for part in ("choices", "choice"):
            if part in out:
                said[part] = dumped(out[part])
        return [score, said]


def statements(ofx, content, how, room):
    try:
        return ofx.statements("s.ofx", raw_of(content), how, room)
    except ofx.TooMany:
        return "too many"
    except ValueError as e:
        return {"refused": str(e)}


def line(name, args, said):
    return "\t".join((name, json.dumps(args), json.dumps(said)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.importers import _ofx, common, payments_ofx
    chance = random.Random("payments-ofx")
    lookup = payments_ofx.lookup
    uploads = (recorded(lookup) + spaced_values() + empty_first() + amounts_and_dates() + kinds_and_currencies() + texts() + accounts_and_keys()
               + choosing(lookup) + shapes() + [made(chance, lookup) for _ in range(300)])
    out = [line("ofx", args, parsed(payments_ofx, common, *args)) for args in uploads]
    out += [line("read", args, statements(_ofx, *args)) for args in reads()]
    for name, content in kinds():
        out.append(line("kind", [name, content], _ofx.kind(name, raw_of(content))))
    return out
