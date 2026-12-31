"""keys_source: a function's name, its arguments as a JSON list, then what the server's own code gives for them as
JSON, or ! where it refuses them. The arguments are read back with a fraction kept as the FHIR importer keeps one, and
the result is made from what was read. A key form that is an expression inside a longer function is taken from the
server's source by what it says and evaluated: one that was rewritten is no longer found, and no table is written."""
import ast, hashlib, io, json, math, os, random, re, sys, tempfile, unicodedata
import xml.etree.ElementTree as ET

CRATE = "records"
UNICODE = "15.0.0"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SPACES = ["\t", "\n", "\x0b", "\x0c", "\r", "\x1c", "\x1d", "\x1e", "\x1f", " ", "\x85", "\xa0", "\u1680", "\u2000",
          "\u2007", "\u200a", "\u2028", "\u2029", "\u202f", "\u205f", "\u3000"]
# letters whose lower case is its own matter, marks, digits of other kinds and scripts, what is no space though it
# looks like one, what prints nothing, and what Unicode 15.0 lacks (and a later one has)
ODD = ["A", "b", "Z", "\xc9", "e\u0301", "\u0130", "I", "\u0131", "\u03a3\u0391\u03a3", "\u03a3", "\u212a", "\u1e9e",
       "\u03b2\u2082", "\xb2", "\xbd", "\xb5", "\u03bc", "\u0663", "\uff15", "\U0001d7d9", "\u200b", "\u180e", "\ufeff",
       "\x00", "\x7f", "'", '"', "\\", "|", ":", "^", "#", "-", "/", "\u0378", "\u1c89", "\U0001f600", "\ue000"]
NUMBERS = [None, True, False, 0, 1, 5, -1, 10**20 + 1, 10**30, 0.0, -0.0, 5.0, 1.5, 1.005, 100000.0, 1e16, 1e-05,
           float("inf"), float("-inf"), float("nan")]
ROW = ["a", None, 0, 0.0, 5.0, True, ["x", "it's"], {"a": 1.5}]   # the row whose three hashes differ


def text(chance, most=6):
    return "".join(chance.choice(SPACES if chance.randrange(3) == 0 else ODD) for _ in range(chance.randrange(most)))


def value(chance, depth=0):
    kind = chance.randrange(10 if depth < 2 else 8)
    if kind < 5:
        return text(chance)
    if kind == 5:
        return chance.choice(NUMBERS)
    if kind == 6:
        return chance.choice([None, "", " ", "0", "None", [], {}])
    if kind == 7:
        return chance.randrange(-1000, 1000) / chance.choice([1, 8, 1000])
    if kind == 8:
        return [value(chance, depth + 1) for _ in range(chance.randrange(3))]
    return {text(chance): value(chance, depth + 1) for _ in range(chance.randrange(3))}


class Source:
    """The server's expressions, by file and what they say"""

    def __init__(self):
        self.files = {}

    def __call__(self, path, expression, **names):
        if path not in self.files:
            with open(os.path.join(ROOT, "server", path), encoding="utf-8") as f:
                self.files[path] = list(ast.walk(ast.parse(f.read())))
        wanted = ast.parse(expression, mode="eval").body
        shape = ast.dump(wanted)
        node = next((n for n in self.files[path] if type(n) is type(wanted) and ast.dump(n) == shape), None)
        if node is None:
            raise RuntimeError(f"server/{path} no longer has: {expression}")
        return eval(compile(ast.Expression(node), path, "eval"), dict(names))


def server():
    """The server's modules a key comes from. Nothing of them goes outside as they are imported."""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import importlib
    names = ("importers.ccda", "importers.epic_mychart", "importers.carespace", "importers.csv_labs",
             "importers.pdf_labs", "importers.fhir", "importers._claims", "importers._payments",
             "importers.payments_ofx", "manual_items", "edits", "oop", "offsite", "preview")
    return {name.rpartition(".")[2].lstrip("_"): importlib.import_module("server." + name) for name in names}


def functions(m, src):
    """name -> what the server makes of the row's arguments"""
    ccda, epic, care, fhir, claims, pay = (m[n] for n in
                                           ("ccda", "epic_mychart", "carespace", "fhir", "claims", "payments"))
    pdf, ofx, manual, edits = m["pdf_labs"], m["payments_ofx"], m["manual_items"], m["edits"]
    CCDA, EPIC, CARE, PDF = "importers/ccda.py", "importers/epic_mychart.py", "importers/carespace.py", "importers/pdf_labs.py"
    CSV, FHIR = "importers/csv_labs.py", "importers/fhir.py"

    def payment_key(p):
        return m["oop"].payment_key(p)

    def repeats(name, rows):
        keys = pay.Keys(name)
        return [keys(*fields) for fields in rows]

    def unique(which, rows):
        if which == "ccda":
            out = ccda._Out.__new__(ccda._Out)
            out.keys, out.shared = set(), set()
        else:
            out = epic._Out()
        return [out.unique(key, *fields) for key, fields in rows]

    def renumbered(have, keys):
        data = {"outOfPocket": {"payments": [{"key": k} for k in keys]}}
        manual.own_payment_keys(data, have)
        return [p["key"] for p in data["outOfPocket"]["payments"]]

    def first_unused(rows):
        out = claims.Claims("claims-csv")
        return [out.key(*candidates) for candidates in rows]

    def claim_keys(name, pairs, asked):
        key = claims.claim_keys(name, [tuple(p) for p in pairs])
        return [key(cid, date) for cid, date in asked]

    def ofx_account(account_key, bank, account):
        key = src("importers/payments_ofx.py",
                  "account_key if isinstance(account_key, str) and _KEY.fullmatch(account_key) else None",
                  account_key=account_key, _KEY=ofx._KEY)
        return ofx.lookup(key, bank, account) if key else None   # (_read's own condition)

    def agreed(*said):
        assert len(set(said)) == 1, f"the importers write a series suffix differently: {said}"
        return said[0]

    def series_suffix(style, unit, name):
        out = ""
        if unit is not None:
            s = {"unit": unit}
            out = agreed(src(CCDA, """f"|{g['unit']}\"""", g=s), src(EPIC, """f"|{g['unit']}\"""", g=s),
                         src(CSV, """f"|{s['unit']}\"""", s=s), src(CARE, """f"|{s['unit']}\"""", s=s),
                         src(FHIR, 'f"|{extra(s)}"', extra=src(FHIR, 'lambda s: s["unit"]'), s=s))
        if name is None:
            return out
        s = {"name": name}
        if style == "as is":
            return out + agreed(src(CCDA, """f"|{s['name']}\"""", s=s), src(CSV, """f"|{s['name']}\"""", s=s))
        return out + agreed(src(EPIC, """f"|{s['name'].strip().lower()}\"""", s=s),
                            src(FHIR, 'f"|{extra(s)}"', extra=src(FHIR, 'lambda s: s["name"].strip().lower()'), s=s))

    def unhashed(key):
        """None where the server, given no id to go by, went on to a hash"""
        return None if re.fullmatch(r"[^:]+:h:[0-9a-f]{16}", key) else key   # the whole of a hash key

    def epic_series(loinc, code, form):
        """The key of an Epic series, where it is of the form asked for: the server goes on past an empty code"""
        said = src(EPIC, """f"loinc:{loinc}" if loinc else f"{NAME}:component|{s['code']}" if s.get("code") else f"{NAME}:name|{name.strip().lower()}\"""",
                   NAME=epic.NAME, loinc=loinc, s={"code": code}, name="made up")
        return said if said.startswith(form) else None

    def claim_id(name, cid):
        cid = src("importers/claims_csv.py", 'first["claim"] or None', first={"claim": cid})
        return src("importers/claims_csv.py", 'f"{NAME}:{claim_id}"', NAME=name, claim_id=cid) if cid else None

    def claim_dated_id(name, cid, date):
        cid = src("importers/claims_csv.py", 'first["claim"] or None', first={"claim": cid})
        return src("importers/claims_csv.py", 'f"{NAME}:{claim_id}|{date}"', NAME=name, claim_id=cid,
                   date=date) if cid else None

    def document_key(hexed):
        from server import doc_sha, security
        held = security._pepper
        try:
            security.set_pepper(held or bytes(range(32)))
            sha = doc_sha.of_bytes(None, bytes.fromhex(hexed))
        finally:
            security.set_pepper(held)
        return src("doc_add.py", '"documents:" + sha', sha=sha)

    def claim_key_id(name, key):
        c = {"claimKey": key}
        src("importers/claims_uhc.py", 'det.get(c.get("claimKey")) or {}', det={}, c=c)   # the import looks it up first
        return src("importers/claims_uhc.py", """c.get("claimKey") and f"{NAME}:key:{c['claimKey']}\"""",
                   NAME=name, c=c) or None

    def unique_shared(rows):
        out = ccda._Out.__new__(ccda._Out)
        out.keys, out.shared = set(), set()
        for key, fields in rows:
            out.unique(key, *fields)
        return sorted(out.shared)

    def from_bytes(hexed, read):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "made-up")
            with open(path, "wb") as f:
                f.write(bytes.fromhex(hexed))
            return read(path)

    def pdf_file_id(hexed):
        return src(PDF, """f"{NAME}:file:{rep['digest']}\"""", NAME=pdf.NAME, rep={"digest": from_bytes(hexed, pdf._sha16)})

    def fhir_id(source, kind, ident):
        r = {"resourceType": kind, "id": ident, "meta": {"source": source}}
        assert fhir._server(r) == source
        return unhashed(fhir.resource_key(r, True))

    def fhir_identifier_id(kind, system, ident):
        return unhashed(fhir.resource_key({"resourceType": kind, "identifier": [{"system": system, "value": ident}]}))

    def ccda_id(root, extension, null_flavor):
        entry = ET.Element(ccda.H + "entry")
        ET.SubElement(entry, ccda.H + "id", {"root": root, "extension": extension, "nullFlavor": null_flavor})
        return ccda._idkey(entry)

    def epic_visit_id(kind, key):
        out = epic._Out()
        out.add("2026-01-02T12:00:00", kind, "made up", key=key)
        return out.events[0]["key"]

    def epic_last_id(key):
        return key + src(EPIC, '":last"') if src(EPIC, """":h:" in x["key"]""", x={"key": key}) else key

    return {
        "hash_a": lambda name, fields: claims.hkey(name, *fields),
        "hash_b": lambda name, fields: care.hkey(*fields),
        "hash_c": lambda name, fields: ccda._hkey(*fields),
        "fhir_hash": lambda fields: fhir.hkey(*fields),
        "pdf_hash": lambda fields: pdf._hkey(*fields),
        "epic_hash": lambda fields: epic._hkey(*fields),
        "csv_key": lambda t, test, reported, unit: m["csv_labs"]._key(
            {"t": t, "test": test, "reported": reported, "unit": unit}),
        "manual_key": lambda fields: manual._hkey(*fields),
        "build_key": edits.content_key,
        "build_day_key": edits.day_key,
        "rule_key": lambda source, kind, title: src("edits.py", '"rule:" + _h(look["source"], shown["k"], shown["title"])',
                                                    _h=edits._h, look={"source": source}, shown={"k": kind, "title": title}),
        "payment_key": payment_key,
        "payment_text": pay.clean,
        "repeats": repeats,
        "unique": unique,
        "renumbered": renumbered,
        "first_unused": first_unused,
        "claim_keys": claim_keys,
        "claim_id": claim_id,
        "claim_dated_id": claim_dated_id,
        "claim_detail_id": lambda name, dk: src("importers/claims_bcbs.py", 'f"{NAME}:id:{dk}"', NAME=name, dk=dk),
        "claim_key_id": claim_key_id,
        "unique_shared": unique_shared,
        "document_key": document_key,
        "ofx_account": ofx_account,
        "series_suffix": series_suffix,
        "loinc_series": lambda code: epic_series(code, None, "loinc:"),
        "pdf_loinc_series": lambda code, unit: src(PDF, """f"loinc:{code}" + (f"|{s['unit'].strip()}" if s["split"] else "")""",
                                                   code=code, s={"unit": unit or "", "split": unit is not None}) if code else None,
        "name_unit_series pdf": lambda name, unit: src(PDF, """f"{NAME}:{' '.join(name.split()).lower()}|{s['unit'].strip()}\"""",
                                                       NAME=pdf.NAME, name=name, s={"unit": unit}),
        "name_unit_series csv": lambda name, unit: src(CSV, """f"csv:{' '.join(name.split()).lower()}|{s['unit'].strip()}\"""",
                                                       name=name, s={"unit": unit}),
        "file_print": lambda hexed: from_bytes(hexed, m["offsite"].sha256_of),
        "pdf_file_id": pdf_file_id,
        "fhir_id": fhir_id,
        "fhir_identifier_id": fhir_identifier_id,
        "fhir_labitem_id": lambda day, org: src(FHIR, """f"fhir:labitem:{day}" + (f"|{org}" if orgs_on[day] > 1 else "")""",
                                                day=day, org=org, orgs_on={day: 1 if org is None else 2}),
        "fhir_labday_id": lambda day: src(FHIR, 'f"fhir:labday:{day}"', day=day),
        "fhir_content_id": lambda base, i: src(FHIR, 'rkey(r) + (f"#content/{i}" if i > 1 else "")',
                                               rkey=lambda r: base, r=None, i=i),
        "fhir_presented_id": lambda base, i: src(FHIR, 'f"{rkey(r)}#presentedForm/{i}"', rkey=lambda r: base, r=None, i=i),
        "fhir_series": lambda code, apart: src(FHIR, """f"loinc:{s['loinc']}" if s["loinc"] else f"fhir:{s['code']}" + (f"|{s['apart']}" if s["apart"] else "") if s["code"] else None""",
                                               s={"loinc": None, "code": code, "apart": apart}),
        "fhir_number_text": fhir.fmt,
        "ccda_id": ccda_id,
        "ccda_stay_id": lambda key: src(CCDA, 'key + ":stay"', key=key),
        "ccda_series": lambda system, code, apart: ccda._Out.series_key({"loinc": None, "code": (system, code), "apart": apart}),
        "epic_visit_id": epic_visit_id,
        "epic_last_id": epic_last_id,
        "epic_labday_id": lambda day, org: src(EPIC, """f"{NAME}:labday:{day}" + (f"|{org}" if org else "")""",
                                               NAME=epic.NAME, day=day, org=org),
        "epic_document_id": lambda path: src(EPIC, 'f"{NAME}:document:{rel[len(root):]}"', NAME=epic.NAME,
                                             rel="made up/" + path, root="made up/"),
        "epic_component_series": lambda code: epic_series(None, code, "epic-mychart:component|"),
        "epic_name_series": lambda name: src(EPIC, 'f"{NAME}:name|{name.strip().lower()}"', NAME=epic.NAME, name=name),
        "carespace_labitem_id": lambda day, panel: src(CARE, 'f"{NAME}:labitem:{day}|{pan.strip().lower()}"',
                                                       NAME=care.NAME, day=day, pan=panel),
        "carespace_labday_id": lambda day: src(CARE, 'f"{NAME}:labday:{day}"', NAME=care.NAME, day=day),
        "carespace_document_id": lambda name: src(CARE, 'f"{NAME}:document/{name}"', NAME=care.NAME, name=name),
        "carespace_series": lambda vital, base: src(CARE, """f"loinc:{loinc}" if loinc else f"{NAME}:{'vital' if s.get('vital') else 'name'}|{s['base'].lower()}\"""",
                                                    NAME=care.NAME, loinc=None, s={"vital": vital, "base": base}),
        "pdf_result_id": lambda layout, specimen, order: unhashed(src(
            PDF, 'f"{NAME}:{lay_name}:{keyed}|{order.lower()}" if specimen else _hkey(lay_name, t, order)',
            NAME=pdf.NAME, lay_name=layout, keyed=specimen, specimen=specimen, order=order, t="", _hkey=pdf._hkey)),
        "pdf_repeat_id": lambda key, t, order: src(PDF, 'f"{key}|{t}|{order}"', key=key, t=t, order=order),
        "pdf_labday_id": lambda day: src(PDF, 'f"{NAME}:labday:{day}"', NAME=pdf.NAME, day=day),
        "csv_labday_id": lambda day: src(CSV, 'f"csv:labday:{day}"', day=day),
        "is_day_key": m["preview"].day_key,
        "is_record_key": m["preview"]._record_key,
        "is_plain_key": m["preview"]._plain,
        "named_key": m["preview"]._named,
        "said_source": m["preview"]._said_source,
    }


def hash_rows(chance):
    lists = [ROW, [], [""], [None], [None, None], ["a\x1fb"], ["a", "b"], ["a\x1f", "b"], ["a", "\x1fb"],
             ["a \x1f b"], ["a", " ", "b"], [" A  b\t"], ["\u03a3\u0391\u03a3"], ["\u0391\u03a3", "\u0391"],
             NUMBERS, [[]], [{}], [[0.0, None, "it's", 'say "x"', "\u200b"]]]
    lists += [[v] for v in NUMBERS] + [[c + "X" + c] for c in SPACES] + [[c] for c in ODD]
    while len(lists) < 200:
        lists.append([value(chance) for _ in range(chance.randrange(1, 7))])
    for fields in lists:
        yield "hash_a", ["fhir", fields]
        yield "hash_b", ["carespace", fields]
        yield "hash_c", ["ccda", fields]
    for n in range(200):
        row = [text(chance, 8) for _ in range(4)]
        if n < len(SPACES):
            row = [SPACES[n] + "T" + SPACES[n]] * 4
        yield "csv_key", row


def key_rows(chance):
    for fields in ([], ROW, NUMBERS, ["rx", "2026-01-02", "A  Drug", None, ""], [["x"], {}]):
        for name in ("fhir_hash", "pdf_hash", "epic_hash", "manual_key"):
            yield name, [fields]
    times = [None, "", 0, False, "2026-01-02T03:04:05+00:00", "2026-01-02", "\u0130" * 20, "  2026-01-02 03:04  ", 20260102]
    for t in times:
        for name in ("build_key", "build_day_key"):
            yield name, ["lab", t, " Made  Up "]
            yield name, [None, t, 5.0]
    for row in (["My Portal", "visit", " Office  Visit "], [None, 0, 5.0], ["\u03a3", "a\x1f", ""]):
        yield "rule_key", row

    base = {"d": "2026-01-02", "payee": "Made  Up Pharmacy", "account": "Checking", "memo": "copay\x1f1"}
    large = int(sys.float_info.max)
    amounts = [1, 1.005, -0.0, 0, 0.0, True, False, 2.675, 0.125, -0.001, 12.5, 10**22 + 1, 2**63, -2**63, 2**64 + 1,
               1e22, 1e300, float("inf"), float("-inf"), float("nan"), large, large + 2**969, large + 2**970,
               -large - 2**970, int("9" * 400), -int("9" * 400), None, "", "12.5", " 1 ", [1, 2.0], {"v": 1}]
    for amount in amounts:
        yield "payment_key", [{**base, "amount": amount}]
    yield "payment_key", [base]
    yield "payment_key", [{}]
    for key in ("pay:h:made-up", "  kept  ", "", " ", "\x1c\x1f", "\u200b", None, 5, 0, ["k"], True):
        yield "payment_key", [{**base, "amount": 3, "key": key}]
    for refused in ([], None, "x", 5):
        yield "payment_key", [refused]
    for _ in range(60):
        yield "payment_key", [{k: value(chance) for k in ("d", "payee", "amount", "account", "memo", "key")
                               if chance.randrange(4)}]

    texts = ["", "   ", " A  b\t\nc ", "a\x00b\x01c", "a\u200bb\ufeffc", "a\u202eb", "a\u0378b\u1c89c\ue000d",
             "x" * 10, "ab cd ef", "\U0001f600" * 6, "e\u0301" * 5] + ["a" + c + "b" for c in SPACES]
    texts += [text(chance, 30) for _ in range(60)]
    for n, said in enumerate(texts):
        yield "payment_text", [said, [0, 1, 3, 5, 80][n % 5]]

    rows = [["2026-01-02", "Made Up", "5.00", "", ""], ["2026-01-02", "made up ", "5.00", "", ""],
            ["2026-01-03", "Made Up", "5.00", "", ""]]
    yield "repeats", ["payments-csv", [rows[0], rows[1], rows[2], rows[0], rows[0]]]
    yield "repeats", ["payments-qif", []]
    for which in ("ccda", "epic"):
        a, b = ["2026-01-02", "problem", "x"], ["2026-01-02", "problem", "y"]
        hashed = functions_hash(which, a)
        yield "unique", [which, [["id:1", a], ["id:1", a], ["id:1", a], ["id:1", a], ["id:1", b], ["id:2", b]]]
        yield "unique", [which, [[hashed + ":2", a], [hashed, a], [hashed, a], [hashed, a]]]
    yield "renumbered", [[], ["a", "a", "a"]]
    yield "renumbered", [["a", "a:2"], ["a", "a:2", "a", "b"]]
    yield "renumbered", [["a:3"], ["a", "a", "a", "a"]]
    yield "first_unused", [[["a", "b"], ["a", "b"], ["a", "b"], ["", None, "c"], [None, ""], ["d"], ["c", "d", "e"]]]

    pairs = [["A1", "2026-01-01"], ["A1", "2026-01-02"], ["B2", "2026-01-01"], ["C3", "2026-01-01"],
             ["C3", "2026-01-01"], ["", "2026-01-01"], [None, "2026-01-01"], ["D4", ""], [0, "2026-01-01"],
             [5, "2026-01-01"], [5.0, "2026-01-01"], [6, "2026-01-01"], [6.0, "2026-01-02"], [1, "2026-01-01"],
             [True, "2026-01-01"], ["7", "2026-01-01"], [7, "2026-01-01"], [10**30, "2026-01-01"],
             [1e30, "2026-01-02"], [2**53 + 1, "2026-01-01"], [float(2**53), "2026-01-02"], [-0.5, "2026-01-01"],
             [-3, "2026-01-01"], [-3.0, "2026-01-02"]]
    yield "claim_keys", ["bcbs", pairs, pairs + [["Z", "2026-01-01"], ["A1", ""], ["A1", "2025-01-01"]]]
    yield "claim_keys", ["uhc", [[[], ""], [{}, "2026-01-01"]], [[[], "2026-01-01"], [{}, ""]]]
    yield "claim_keys", ["uhc", [[["x"], "2026-01-01"]], []]
    yield "claim_keys", ["uhc", [[{"a": 1}, "2026-01-01"]], []]
    yield "claim_keys", ["uhc", [[["x"], ""]], [[["x"], ""]]]
    yield "claim_keys", ["uhc", [], [[["x"], "2026-01-01"]]]

    days = ["2026-01-02", "", "2026"]
    orgs = ["Made Up Clinic", "", "a|b", " \u03a3 "]
    yield "claim_id", ["claims-csv", ""]
    yield "claim_dated_id", ["claims-csv", "", "2026-01-02"]
    for name in ("claim_id", "claim_detail_id"):
        for said in orgs:
            yield name, ["claims-csv", said]
    yield "claim_dated_id", ["claims-csv", "12-3", "2026-01-02"]
    for key in [*NUMBERS, "", " ", "K1", [], {}, [1, "a"], {"a": None}]:
        yield "claim_key_id", ["uhc", key]
        yield "epic_component_series", [key]
    good = "0123456789abcdef" * 4
    for bank, account in (("123456789", "000111"), ("", ""), ("a\x1f", "b"), ("a", "\x1fb"), ("\u03b2", "\U0001f600")):
        yield "ofx_account", [good, bank, account]
    for key in (good.upper(), good[:-2], good + "00", "", "z" * 64, good[:-1] + " ", good + "\n", "\u0663" * 64):
        yield "ofx_account", [key, "1", "2"]
    names = [None, "", " Made Up ", "\x1fHGB\x1f", "\u0391\u03a3 ", "\u0130", "a|b"]
    for unit in (None, "", "mg/dL", " MG/DL "):
        for name in names:
            for style in ("as is", "lower"):
                yield "series_suffix", [style, unit, name]
    for code in ("718-7", "", " 1-2 "):
        yield "loinc_series", [code]
        for unit in (None, "", "g/dL", " \u03bcL\x1f", "a\x1fb"):
            yield "pdf_loinc_series", [code, unit]
    for n in range(80):
        name, unit = text(chance, 14), text(chance, 6)
        yield "name_unit_series " + ("pdf" if n % 2 else "csv"), [name, unit]
    for data in (b"", b"made up", bytes(range(256)) * 300, b"a" * 65536, b"a" * 65537):
        # a long one is written as its hex all the same: the table stays readable by its short rows
        if len(data) <= 1000:
            yield "file_print", [data.hex()]
            yield "pdf_file_id", [data.hex()]
    long = (bytes(range(251)) * 9).hex()
    yield "file_print", [long]
    yield "pdf_file_id", [long]

    for kind in ("", "Observation"):
        for ident in ("", 0, 0.0, False, None, [], {}):
            yield "fhir_id", ["", kind, ident]
            yield "fhir_identifier_id", [kind, "urn:x", ident]
        yield "fhir_id", ["", kind, "a"]
        yield "fhir_id", ["", kind, "a:h:b"]
        yield "fhir_identifier_id", [kind, "urn:x", "a"]
    ids = ["abc", "5", 5, 5.0, -0.0 + 1, 1e16, 1e-05, 10**30, True, ["a"], {"a": 1.5}, " x ", "a/b|c", float("nan")]
    for source in ("", "https://ehr.invalid/fhir", "urn:made up"):
        for ident in ids:
            yield "fhir_id", [source, "Observation", ident]
    for system in ["", None, 0, 0.0, False, [], {}, "urn:x", 5.0, True, ["s"]]:
        for ident in ("v1", 5, 5.0, ["v"]):
            yield "fhir_identifier_id", ["Condition", system, ident]
    for day in days:
        yield "fhir_labday_id", [day]
        yield "carespace_labday_id", [day]
        yield "pdf_labday_id", [day]
        yield "csv_labday_id", [day]
        for org in [None, *orgs]:
            yield "fhir_labitem_id", [day, org]
        for org in orgs:
            yield "epic_labday_id", [day, org]
            yield "carespace_labitem_id", [day, org]
            yield "carespace_document_id", [org]
            yield "epic_document_id", [org]
    for i in (1, 2, 3, 10):
        yield "fhir_content_id", ["fhir:DocumentReference/a", i]
        yield "fhir_presented_id", ["fhir:DiagnosticReport/a", i]
    for code in ("http://loinc.org|1-2", "|x", ""):
        for apart in ("", "urine", "\u03a3 "):
            yield "fhir_series", [code, apart]
    for number in ("2.0", "2.50", "0.000001", "1E2", "1e2", "-0", "-0.0", "5", "5.0", "100000000000000000000",
                   "1234567.0", "1234567e0", "1e400", "-1e400", "NaN", "Infinity", "-Infinity", "1.5e-7", "1e-5",
                   "123456.5e0", "999999.5e0", '"2.00"', '""', "true", "false", "null", '["a", 2.0]', '{"v": 2.50}'):
        yield "fhir_number_text", Raw("[" + number + "]")
    roots = ["", " ", "1.2.3", " 1.2.3\x1f", "\xa0r\xa0", "a^b", "\u200b"]
    for root in roots:
        for extension in ("", " ", "e1", "\x1ce 2 "):
            yield "ccda_id", [root, extension, ""]
        yield "ccda_id", [root, "e", "UNK"]
    for key in ("ccda:1^a", "ccda:h:0123456789abcdef", "epic-mychart:h:1:2", "x:h:", ""):
        yield "ccda_stay_id", [key]
        yield "epic_last_id", [key]
    for kind in ("visit", "stay", "lab", "med"):
        for key in ("ccda:1^a", "ccda:h:0123456789abcdef", "ccda:1^a:stay", "epic-mychart:x", "other ccda:"):
            yield "epic_visit_id", [kind, key]
    for system, code, apart in (("2.16", "1-2", ""), ("", "", "urine"), ("a|b", "c", " x ")):
        yield "ccda_series", [system, code, apart]
    for name in names[1:]:
        yield "epic_name_series", [name]
        for vital in (True, False):
            yield "carespace_series", [vital, name]
        yield "pdf_result_id", ["quest", "SP 1", name]
        yield "pdf_result_id", ["quest", "", name]
        yield "pdf_repeat_id", ["pdf-labs:quest:1|x", "2026-01-02T12:00:00", name]

    good_keys = ["fhir:labitem:2026-01-02", "carespace:labday:2026-01-02", "x:lab" + "day:2026-01-02|org",
                 "a b\n:labitem:\u0662026-01-\uff10\U0001d7d9", "csv:labday:2026-01-02\n"]
    yield from (("is_day_key", [k]) for k in good_keys)
    for key in good_keys:
        for n in range(len(key) + 1):
            yield "is_day_key", [key[:n]]
            for c in (":", "|", "\n", "x", "0", "\xb2", "\r", "\u2028"):
                if chance.randrange(5) == 0:
                    yield "is_day_key", [key[:n] + c + key[n:]]
                    yield "is_day_key", [key[:n] + c + key[n + 1:]]
    yield from (("is_day_key", [k]) for k in (None, 5, "a|b:labday:2026-01-02", "a:b:labday:2026-01-02",
                                               ":labday:2026-01-02", "a:labweek:2026-01-02",
                                               "a:labday:2026-01-02\n\n", "a:labday:2026-01-02\nx"))


def source_rows(chance):
    keys = ["", " ", "\x1c", "abc", "a|b", ":", "a:", ":b", "ccda:1.2^3", "ccda:1.2", "fhir:Observation/5",
            "fhir:srv|Observation/5", "fhir:https://ehr.invalid/fhir|Observation/5", "fhir:Observation?identifier=|5",
            "carespace:document/made up.pdf", "a|b:c", "a:b:c", "ccda:h:0123456789abcdef", "x:h:", "loinc:718-7",
            "fhir:labday:2026-01-02", "fhir:labitem:2026-01-02|Made Up", "csv:labday:2026-01-02\n",
            "fhir:labitem:2026-01-02x", "epic-mychart:document:letters/made up.pdf", "\u03a3:\u03a3"]
    keys += [text(chance, 10) + ":" + text(chance, 6) for _ in range(40)]
    for key in keys:
        yield "is_record_key", [key]
        yield "is_plain_key", [key]
    for key in (None, 5, ["ccda:1"]):
        yield "is_record_key", [key]
        yield "is_plain_key", [key]
    for key in keys:
        yield "named_key", [key, "Made Up Hospital"]
    for source in ("", "https://ehr.invalid/fhir", "a|b", " \u03a3 "):
        yield "named_key", ["ccda:1.2^3", source]
    said = [None, "", " ", "Made Up Hospital", " \x1cMade Up\xa0", "https://ehr.invalid/fhir#req-1", "#req-1",
            " https://ehr.invalid/fhir #1", 0, 5, 5.0, True, False, [], ["a"], {}, {"a": 1}]
    for one in said:
        yield "said_source", [{"ver": {"server": one}}]
        yield "said_source", [{"ver": {"source": one}}]
        yield "said_source", [{"ver": {"server": one, "source": "Made Up Clinic"}}]
        yield "said_source", [{"ver": one}]
        yield "said_source", [one]
    yield "said_source", [{"source": "not of its version"}]


class Raw(str):
    """A row's arguments already written, for a number whose text matters"""


def functions_hash(which, fields):
    m = server()
    return (m["ccda"] if which == "ccda" else m["epic_mychart"])._hkey(*fields)


def late_rows():
    """Cases added after the others, at the end, so that no row before them changes"""
    for server_ in ("https://ehr.invalid/fhir#r1#r2", "a#b#c", " #b#c ", "a# #c"):
        yield "said_source", [{"ver": {"server": server_, "source": "Made Up Clinic"}}]
    for key in ("a:b:c:h:x", "epic-mychart:med|Made Up|x:h:0123456789abcdef", "a:b:c:d:h:", "a:b:c:hx"):
        yield "epic_last_id", [key]


def stored_rows():
    """Added after late_rows, at the end, for the same reason"""
    a, b = ["2026-01-02", "problem", "x"], ["2026-01-02", "problem", "y"]
    yield "unique_shared", [[]]
    yield "unique_shared", [[["id:1", a], ["id:2", a]]]
    yield "unique_shared", [[["id:1", a], ["id:1", a], ["id:1", b]]]
    yield "unique_shared", [[["id:2", a], ["id:1", a], ["id:2", b], ["id:1", b], ["id:3", a]]]
    yield "unique_shared", [[[functions_hash("ccda", a), b], ["id:1", a], ["id:1", a], ["id:1", a]]]
    for data in (b"", b"made up", bytes(range(256)), b"a" * 997):
        yield "document_key", [data.hex()]


def rows():
    if unicodedata.unidata_version != UNICODE:
        raise RuntimeError(f"keys_source needs the Python with Unicode {UNICODE}")
    chance = random.Random("keys_source")
    yield from hash_rows(chance)
    yield from key_rows(chance)
    yield from source_rows(random.Random("keys_source sources"))
    yield from late_rows()
    yield from stored_rows()


def lines():
    m = server()
    made = functions(m, Source())
    out, seen = [], set()
    for name, args in rows():
        written = args if isinstance(args, Raw) else json.dumps(args)
        if (name, written) in seen:
            continue
        seen.add((name, written))
        read = json.loads(written, parse_float=m["fhir"].Decimal)
        try:
            said = json.dumps(made[name](*read))
        except (AttributeError, TypeError, ValueError):
            said = "!"
        out.append(f"{name}\t{written}\t{said}")
    return out
