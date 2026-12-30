#!/usr/bin/env python3
"""tools/anonymise.py (#34): an anonymised copy of an export still imports, the same, and keeps none of the names,
identifiers or dates of the original.

Runs the tool over every fictional importer fixture (tests/fixtures/importers/<NAME>/<case>/ and the Apple Health
export), imports the original and the copy with server/importers, and compares what came out. Then the unsafe
inputs it must refuse, and the pieces (dates, free text, identifiers) on their own.

  python tests/test_anonymise.py
"""
import ast, base64, io, json, os, re, shutil, stat, subprocess, sys, tempfile, time, unittest, zipfile
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import anonymise as A                  # noqa: E402
from server import importers as reg    # noqa: E402
from server.importers import payments_ofx as P   # noqa: E402
from server.importers import payments_qif as Q   # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "importers")
TOOL = os.path.join(ROOT, "tools", "anonymise.py")
CASES = [(name, os.path.join(FIX, name, case)) for name in sorted(os.listdir(FIX))
         for case in sorted(os.listdir(os.path.join(FIX, name))) if os.path.isdir(os.path.join(FIX, name, case))
         and name != "pdf-labs"]
CASES.append(("apple-health", os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export")))
SEED = "test_anonymise"

# What the fixtures name: none of it may be left in a copy (words are matched whole, ignoring case).
PEOPLE = ["Robin", "Casey", "Fairweather", "Morgan", "Quill", "Rowan", "Ellis", "Jordan", "Pike", "Avery", "Lin",
          "Vale", "Okafor", "Rivera", "Jamie", "Patel", "Robin Example", "Jordan Example", "Example Person"]
ORGS = ["Maple Grove", "Riverbend", "Willowbrook", "Lakeshore", "Harbor Point", "Harbor View", "Lakeside",
        "Valley Reference", "Northfield", "Corner Pharmacy", "Riverside General", "Harbor Physical"]
IDS = ["TEST-CCD-0001", "TEST-VISIT-0002", "ENC-1001", "LAB-2001", "MED-3001", "PRB-4001", "4400123", "4400188",
       "BC2026041100071", "BC2026051900188", "UH26030100117", "UH26100700504", "PX-26-0001", "PX-26-0004",
       "EXAMPLE-0042", "FICTIONAL-MBI-0001", "FICT-1001", "7741203", "AUTH-55120", "bb-fict-1", "cs-fixture",
       "1.2.840.114350.1.13.999.2.7.3.698084.8", "doc-0003", "5f1c0a9e2b7d4c61"]
# The OFX and QFX statements (#1164): their leaves that say who and which account, and the payees' own words.
OFX_CASES = ("sgml-102", "xml-211", "qfx", "no-fitid")
OFX_LEAF = re.compile(r"<(NAME|ORG|ACCTID|BANKID|FITID|CHECKNUM|FID|INTU\.BID|INTU\.USERID|ADDR1|CITY|PHONE)>([^<\r\n]+)")
OFX_DATE = re.compile(r"<(DT[A-Z]+)>([0-9]{8})")
OFX_PAYEES = ["Maple Court", "Lakeside", "Harbor", "Northfield", "Example Employer", "Corner", "Café Rosé", "Sunrise",
              "Westside", "Streamflix", "Example Bank", "Example Card", "Lake Road", "Springfield", "fictional-user"]
# The QIF files (#1164, finance 5): their account names' own words and numbers, payees, a check's number, memos, address
QIF_WORDS = ["Everyday", "Rewards", "Maple Court", "Lakeside", "Harbor", "Northfield", "Corner", "Café Rosé", "Sunrise",
             "Example Employer", "Springfield", "Example Index", "000123454471", "1042", "Copay", "Weekly shop", "January rent"]


def ofx_payee_doc(rows, closed, bank="Example Savings"):
    """A statement for the payee tests: OFX 2 (closed) or 1, one row a payee, with its check number or None."""
    def leaf(t, v):
        v = v.replace("&", "&amp;")
        return f"<{t}>{v}</{t}>" if closed else f"<{t}>{v}"
    trns = "".join("<STMTTRN>" + leaf("TRNTYPE", "CHECK" if c else "DEBIT") + leaf("DTPOSTED", f"202603{i + 10}")
                   + leaf("TRNAMT", f"-{i + 10}.00") + leaf("FITID", f"F{i}0000") + (leaf("CHECKNUM", c) if c else "")
                   + leaf("NAME", p) + "</STMTTRN>" for i, (p, c) in enumerate(rows))
    return (('<?xml version="1.0" encoding="UTF-8"?>\n<?OFX OFXHEADER="200" VERSION="211"?>\n' if closed
             else "OFXHEADER:100\nDATA:OFXSGML\nENCODING:UTF-8\n\n")
            + "<OFX><SIGNONMSGSRSV1><SONRS><FI>" + leaf("ORG", bank) + "</FI></SONRS></SIGNONMSGSRSV1>"
            + "<BANKMSGSRSV1><STMTTRNRS><STMTRS>" + leaf("CURDEF", "USD") + "<BANKACCTFROM>" + leaf("BANKID", "121000358")
            + leaf("ACCTID", "98765432101") + leaf("ACCTTYPE", "CHECKING") + "</BANKACCTFROM><BANKTRANLIST>" + trns
            + "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n")


ISO = re.compile(r"(?<!\d)((?:19|20)\d\d)-(\d\d)-(\d\d)(?!\d)")
HL7 = re.compile(r"(?<![\d.])((?:19|20)\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?=\d{0,6}(?:[+-]\d{4})?\")")
US = re.compile(r"(?<![\d/])(\d\d)/(\d\d)/((?:19|20)\d\d)(?!\d)")


def counts(out):
    """What an import holds, for comparing an original with its copy."""
    d = out["data"]
    c = {k: len(d.get(k) or []) for k in ("events", "details", "labs", "costs", "problems", "upcoming", "milestones")}
    c["points"] = sum(len(s.get("pts") or []) for s in d.get("labs") or [])
    c["kinds"] = sorted(e["k"] for e in d.get("events") or [])
    c["labs"] = sorted(s["name"] for s in d.get("labs") or [] if not re.search(r"\(.*\)$", s["name"]))
    c["units"] = sorted(s.get("unit") or "" for s in d.get("labs") or [])
    if d.get("watch"):
        c["metrics"] = sorted((m["key"], len(m.get("pts") or [])) for m in d["watch"].get("metrics") or [])
        c["exercise"] = len(d["watch"].get("exercise") or [])
    return c


def texts(root):
    """(relative path, text) for every file under root, zips unpacked, decoded as UTF-8 or UTF-16."""
    def decode(raw):
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            return raw.decode("utf-16")
        return raw.decode("utf-8", "replace")
    for d, _, names in os.walk(root):
        for n in names:
            p = os.path.join(d, n)
            rel = os.path.relpath(p, root)
            yield rel, rel   # the path itself
            with open(p, "rb") as f:
                raw = f.read()
            if zipfile.is_zipfile(p):
                with zipfile.ZipFile(p) as z:
                    for i in z.infolist():
                        yield f"{rel}!{i.filename}", i.filename
                        yield f"{rel}!{i.filename}", decode(z.read(i))
            else:
                yield rel, decode(raw)


def original_dates(root):
    """{(y, m, d)} for the ISO, HL7 and US dates in the fixture files."""
    out = set()
    for rel, text in texts(root):
        for rx, order in ((ISO, (0, 1, 2)), (HL7, (0, 1, 2)), (US, (2, 0, 1))):
            for m in rx.finditer(text):
                if text[max(0, m.start() - 11):m.start()] == 'extension="':
                    continue   # a C-CDA template's version, not a date about anyone
                g = [int(x) for x in m.groups()]
                try:
                    date(g[order[0]], g[order[1]], g[order[2]])
                except ValueError:
                    continue   # 04/31/2025 in a fixture about bad dates
                out.add((g[order[0]], g[order[1]], g[order[2]], m.group(0)))
    return out


def run(src, dst, **kw):
    kw.setdefault("seed", SEED)
    return A.anonymise(src, dst, **kw)


class Fixtures(unittest.TestCase):
    """The tool over every fictional fixture."""

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.mkdtemp(prefix="anonymise-test-")
        cls.out = {}
        for name, src in CASES:
            dst = os.path.join(cls.work, f"{name}-{os.path.basename(src)}")
            cls.out[(name, src)] = (dst, run(src, dst))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def test_imports_the_same(self):
        for (name, src), (dst, rep) in self.out.items():
            with self.subTest(fixture=os.path.relpath(src, ROOT)):
                files = reg.files_in(dst)
                self.assertEqual(reg.match(files)["importer"].NAME, name, "the registry still picks the same importer")
                a, b = reg.run(reg.files_in(src), name=name), reg.run(files, name=name)
                self.assertEqual(reg.check({"data": b["data"], "warnings": b["warnings"]}, files), [])
                self.assertEqual(counts(a), counts(b))
                self.assertEqual(len(a["warnings"]), len(b["warnings"]))
                self.assertEqual(rep["left_out"], [])

    def test_no_names_or_identifiers_left(self):
        for (name, src), (dst, rep) in self.out.items():
            with self.subTest(fixture=os.path.relpath(src, ROOT)):
                for rel, text in texts(dst):
                    for s in PEOPLE + ORGS:
                        self.assertIsNone(re.search(rf"(?i)(?<![A-Za-z]){re.escape(s)}(?![A-Za-z])", text),
                                          f"{s!r} is still in {rel}")
                    for s in IDS:
                        self.assertNotIn(s, text, f"{s!r} is still in {rel}")

    def test_dates_moved_by_whole_weeks(self):
        for (name, src), (dst, rep) in self.out.items():
            with self.subTest(fixture=os.path.relpath(src, ROOT)):
                off = timedelta(days=rep["offset_days"])
                self.assertEqual(off.days % 7, 0)
                self.assertLessEqual(off.days, -26 * 7)
                orig = original_dates(src)
                moved = {(d + off) for d in (date(y, m, dd) for y, m, dd, _ in orig)}
                out = "\n".join(t for _, t in texts(dst))
                for y, m, d, spelled in orig:
                    if date(y, m, d) in moved or (m, d) == (1, 1):
                        continue   # the same spelling is also a moved date, or a generalised birth date
                    self.assertNotIn(spelled, out, f"the original date {spelled} is still in the copy")
                if orig:
                    self.assertGreater(rep["changed"].get("dates", 0), 0)

    def test_order_and_gaps_kept(self):
        """Events keep their order and the days between them; times of day stay."""
        for (name, src), (dst, rep) in self.out.items():
            if name == "apple-health":
                continue
            with self.subTest(fixture=os.path.relpath(src, ROOT)):
                a = [e["t"] for e in reg.run(reg.files_in(src), name=name)["data"]["events"]]
                b = [e["t"] for e in reg.run(reg.files_in(dst), name=name)["data"]["events"]]
                off = timedelta(days=rep["offset_days"])
                self.assertEqual(len(a), len(b))
                for x, y in zip(sorted(a), sorted(b)):
                    self.assertEqual((date.fromisoformat(x[:10]) + off).isoformat() + x[10:], y)

    def test_birth_dates_generalised(self):
        for case, rel in (("bundle", "patient-everything.json"), ("blue-button", "Patient.ndjson")):
            dst, rep = self.out[("fhir", os.path.join(FIX, "fhir", case))]
            with open(os.path.join(dst, rel), encoding="utf-8") as f:
                text = f.read()
            births = re.findall(r'"birthDate": ?"([^"]+)"', text)
            self.assertTrue(births)
            for b in births:
                self.assertRegex(b, r"^\d{4}-01-01$")
            self.assertEqual(rep["changed"].get("birth dates"), 1)

    def test_notes_and_documents(self):
        dst, rep = self.out[("epic-mychart", os.path.join(FIX, "epic-mychart", "willowbrook-export"))]
        msgs = [os.path.join(d, n) for d, _, ns in os.walk(dst) for n in ns if n.endswith("_messages.json")]
        with open(msgs[0], encoding="utf-8") as f:
            data = json.load(f)
        bodies = [m["body"] for c in data["details"].values() for m in c["messages"]]
        self.assertTrue(all("Text removed." in b for b in bodies), bodies)
        self.assertGreater(rep["changed"]["notes replaced"], 5)
        pdfs = [os.path.join(d, n) for d, _, ns in os.walk(dst) for n in ns if n.endswith(".pdf")]
        self.assertTrue(pdfs)
        for p in pdfs:
            with open(p, "rb") as f:
                self.assertIn(b"Document removed by anonymise.py", f.read())
        self.assertEqual(rep["changed"]["documents replaced"], 1)
        _, bundle = self.out[("fhir", os.path.join(FIX, "fhir", "bundle"))]
        self.assertEqual(bundle["changed"]["documents replaced"], 2)

    def test_report_says_what_to_check(self):
        dst, rep = self.out[("carespace", os.path.join(FIX, "carespace", "full"))]
        text = rep["_report"].text(dst)
        self.assertIn("Changed:", text)
        self.assertIn("people's names", text)
        self.assertIn("free text were kept", text)   # the narrative tables are free text it kept
        self.assertIn("Open the copy and look through it before you share it", text)
        self.assertNotIn(str(abs(rep["offset_days"])), text, "the report doesn't give the offset away")

    def test_ofx_statements_read_the_same_without_accounts_ids_or_payees(self):
        """(#1164) A bank or card statement in OFX or QFX, SGML (unclosed leaves, Windows-1252) or XML: the copy reads
        the same (its rows, its days moved by the run's weeks, every account's payments when each is ticked as all
        care, what is left out), and holds none of the original's account, bank, transaction or check numbers, its
        payees, the bank's name or a payee's address; it is a format the tool knows."""
        key = "ab" * 32
        for case in OFX_CASES:
            src = os.path.join(FIX, "payments-ofx", case)
            dst, rep = self.out[("payments-ofx", src)]
            with self.subTest(case=case):
                off = timedelta(days=rep["offset_days"])
                first = [P.parse(reg.files_in(d), account_key=key)["choices"] for d in (src, dst)]
                self.assertEqual(first[1]["total"], first[0]["total"])
                for end in ("from", "to"):
                    self.assertEqual(first[1][end], (date.fromisoformat(first[0][end]) + off).isoformat())
                items = [[i for l in c["lists"] for i in l["items"]] for c in first]
                self.assertEqual([i["n"] for i in items[1]], [i["n"] for i in items[0]])
                for a, b in zip(*items):   # "Checking …4471": the copy's account is shown with other digits
                    self.assertEqual(b["label"].split("…")[0], a["label"].split("…")[0])
                    self.assertNotEqual(b["label"], a["label"])
                    self.assertRegex(b["label"], r"…[0-9]{4}$", "an account number's digits stay digits")
                read = [P.parse(reg.files_in(d), choose={"whole": [i["name"] for i in its]}, account_key=key)
                        for d, its in zip((src, dst), items)]
                pays = [r["data"]["outOfPocket"]["payments"] for r in read]
                self.assertEqual(sorted((date.fromisoformat(p["d"]) + off, p["amount"]) for p in pays[0]),
                                 sorted((date.fromisoformat(p["d"]), p["amount"]) for p in pays[1]))
                self.assertEqual([read[1]["choice"][k] for k in ("read", "kept", "left_out")],
                                 [read[0]["choice"][k] for k in ("read", "kept", "left_out")])
                self.assertEqual(len(read[1]["warnings"]), len(read[0]["warnings"]))
                self.assertEqual(rep["unknown_format"], [])

                orig = "".join(t for _, t in texts(src))
                copy = "".join(t for _, t in texts(dst))
                leaves = OFX_LEAF.findall(orig)
                self.assertTrue(leaves)
                for tag, value in leaves:
                    value = value.strip()
                    self.assertIsNone(re.search(rf"(?i)(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])", copy),
                                      f"<{tag}>{value} is still in the copy")
                for word in OFX_PAYEES:
                    self.assertIsNone(re.search(rf"(?i)(?<![A-Za-z]){re.escape(word)}(?![A-Za-z])", copy),
                                      f"{word!r} is still in the copy")
                masked = re.findall(r"<ACCTID>(X+)[0-9]", orig)   # a card the bank masks stays masked
                self.assertEqual(re.findall(r"<ACCTID>(X+)[0-9]", copy), masked)
                was, now = OFX_DATE.findall(orig), OFX_DATE.findall(copy)
                self.assertEqual([t for t, _ in now], [t for t, _ in was])
                for (_, a), (_, b) in zip(was, now):
                    self.assertEqual(date(int(b[:4]), int(b[4:6]), int(b[6:])),
                                     date(int(a[:4]), int(a[4:6]), int(a[6:])) + off)


    def test_qif_files_read_the_same_without_account_names_numbers_or_payees(self):
        """(#1164, finance 5) A QIF file from Quicken (cp1252, lists, an account list, a split, a check's address), a
        bank or with decimal commas and day-first dates: the copy reads the same (its rows, its days moved by the run's
        weeks, the same counts offered, the same payments with everything offered ticked, what is left out), its
        headers and the way its dates are written kept, and none of its account names but their kind words, its
        account or check numbers, payees, memos or addresses left. (The card whose dates could be read either way is
        moved as month first, so its copy may settle them: the other Fixtures tests cover it.)"""
        for case in ("quicken-categories", "bank-no-categories", "european-decimal-comma"):
            src = os.path.join(FIX, "payments-qif", case)
            dst, rep = self.out[("payments-qif", src)]
            with self.subTest(case=case):
                off = timedelta(days=rep["offset_days"])
                first = [Q.parse(reg.files_in(d))["choices"] for d in (src, dst)]
                self.assertEqual(first[1]["total"], first[0]["total"])
                for end in ("from", "to"):
                    self.assertEqual(first[1][end], (date.fromisoformat(first[0][end]) + off).isoformat())
                self.assertEqual([(l["key"], [i["n"] for i in l["items"]]) for l in first[1]["lists"]],
                                 [(l["key"], [i["n"] for i in l["items"]]) for l in first[0]["lists"]])
                every = [{l["key"]: [i["name"] for i in l["items"]] for l in c["lists"]} for c in first]
                read = [Q.parse(reg.files_in(d), choose=ch) for d, ch in zip((src, dst), every)]
                pays = [r["data"]["outOfPocket"]["payments"] for r in read]
                self.assertEqual(sorted((date.fromisoformat(p["d"]) + off, p["amount"]) for p in pays[0]),
                                 sorted((date.fromisoformat(p["d"]), p["amount"]) for p in pays[1]))
                self.assertEqual([read[1]["choice"][k] for k in ("read", "kept", "left_out")],
                                 [read[0]["choice"][k] for k in ("read", "kept", "left_out")])
                self.assertEqual(len(read[1]["warnings"]), len(read[0]["warnings"]))
                self.assertEqual(rep["unknown_format"], [])
                orig, copy = ("".join(t for _, t in texts(d)) for d in (src, dst))
                self.assertEqual(re.findall(r"(?m)^!.*$", copy), re.findall(r"(?m)^!.*$", orig), "headers kept")
                was, now = (re.findall(r"(?m)^D([0-9 ][0-9 /.'-]*)$", t) for t in (orig, copy))
                self.assertEqual([re.sub(r"[0-9 ]", "", v) for v in now], [re.sub(r"[0-9 ]", "", v) for v in was], "written the way it was")
                for word in QIF_WORDS:
                    self.assertIsNone(re.search(rf"(?i)(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", copy), f"{word!r} is still in the copy")


class Options(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="anonymise-test-")
        self.addCleanup(shutil.rmtree, self.work, True)

    def files(self, root):
        return {rel: text for rel, text in texts(root)}

    def test_same_seed_same_copy(self):
        src = os.path.join(FIX, "ccda", "maple-grove-ccd")
        a, b, c = (os.path.join(self.work, x) for x in "abc")
        run(src, a)
        run(src, b)
        run(src, c, seed="another")
        self.assertEqual(self.files(a), self.files(b))
        self.assertNotEqual(self.files(a), self.files(c))
        d, e = os.path.join(self.work, "d"), os.path.join(self.work, "e")
        A.anonymise(src, d)
        A.anonymise(src, e)   # no seed: a new key every run
        self.assertNotEqual(self.files(d), self.files(e))

    def test_keep_notes(self):
        src = os.path.join(FIX, "epic-mychart", "willowbrook-export")
        dst = os.path.join(self.work, "out")
        rep = run(src, dst, notes="scrub")
        text = "\n".join(t for _, t in texts(dst))
        self.assertIn("Should I worry about the WBC?", text)
        self.assertIn("Lungs are clear.", text)
        self.assertNotIn("Text removed.", text)
        self.assertNotIn("AUTH-55120", text)            # an identifier inside a letter
        self.assertNotIn("February 20, 2026", text)     # a date inside a letter
        self.assertNotIn("March 9", text)               # ... and one without a year
        self.assertIsNone(re.search(r"Rowan|Ellis|Pike", text))
        self.assertNotIn("notes replaced", rep["changed"])

    def test_keep_organisations(self):
        src = os.path.join(FIX, "claims-csv", "eob")
        dst = os.path.join(self.work, "out")
        run(src, dst, keep_orgs=True)
        with open(os.path.join(dst, "claims.csv"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Valley Reference Laboratory", text)
        self.assertIn("Lakeside Imaging Center", text)
        self.assertNotIn("Morgan Ellis", text)
        self.assertNotIn("PX-26-0001", text)

    def test_jitter(self):
        src = os.path.join(FIX, "fhir", "ndjson")
        dst = os.path.join(self.work, "out")
        rep = run(src, dst, jitter=10)
        a, b = reg.run(reg.files_in(src), name="fhir")["data"], reg.run(reg.files_in(dst), name="fhir")["data"]
        self.assertEqual(counts({"data": a}), counts({"data": b}))
        self.assertGreater(rep["changed"]["values jittered"], 0)
        moved = 0
        for sa, sb in zip(sorted(a["labs"], key=lambda s: s["name"]), sorted(b["labs"], key=lambda s: s["name"])):
            for pa, pb in zip(sa["pts"], sb["pts"]):
                decimals = len(repr(pa[1]).split(".")[1]) if "." in repr(pa[1]) else 0
                self.assertLessEqual(abs(pb[1] - pa[1]), abs(pa[1]) * 0.1 + 0.5 * 10 ** -decimals + 1e-9)
                self.assertEqual(pa[2:4], pb[2:4], "reference ranges are kept")
                moved += pb[1] != pa[1]
        self.assertGreater(moved, 0)

    def test_zip_in_zip_out(self):
        """A zipped export (with the zip of visit records inside it) gives a zip that imports the same."""
        src_dir = os.path.join(FIX, "epic-mychart", "willowbrook-export")
        zpath = os.path.join(self.work, "export.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            for d, _, ns in os.walk(src_dir):
                for n in ns:
                    p = os.path.join(d, n)
                    z.write(p, "willowbrook-export/" + os.path.relpath(p, src_dir))
        rep = run(zpath, None)
        out = rep["output"]
        self.assertTrue(out.endswith("-anonymised.zip") and zipfile.is_zipfile(out))
        self.assertNotIn("willowbrook", os.path.basename(out).lower())
        unpacked = os.path.join(self.work, "unpacked")
        with zipfile.ZipFile(out) as z:
            z.extractall(unpacked)
        a = reg.run(reg.files_in(src_dir), name="epic-mychart")
        b = reg.run(reg.files_in(unpacked), name="epic-mychart")
        self.assertEqual(counts(a), counts(b))
        for rel, text in texts(unpacked):
            self.assertNotIn("Rowan", text, rel)
            self.assertNotIn("Willowbrook", text, rel)

    def test_single_file(self):
        src = os.path.join(FIX, "csv", "excel_utf16", "excel_utf16.txt")
        dst = os.path.join(self.work, "labs.txt")
        run(src, dst)
        with open(dst, "rb") as f:
            raw = f.read()
        self.assertTrue(raw.startswith(b"\xff\xfe"), "the encoding and byte-order mark are kept")
        self.assertIn("\tTriglycerides\t180\tmg/dL\t<150", raw.decode("utf-16"))

    def test_apple_health_owner_and_birth_date(self):
        src = os.path.join(self.work, "apple_health_export")
        os.makedirs(src)
        with open(os.path.join(src, "export.xml"), "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE HealthData [\n<!ELEMENT HealthData ANY>\n]>\n'
                    '<HealthData locale="en_US">\n <ExportDate value="2024-03-13 09:00:00 +0100"/>\n'
                    ' <Me HKCharacteristicTypeIdentifierDateOfBirth="1980-04-02"/>\n'
                    ' <Record type="HKQuantityTypeIdentifierStepCount" sourceName="Robin’s Apple Watch" unit="count"'
                    ' startDate="2024-03-09 10:00:00 -0500" endDate="2024-03-09 10:10:00 -0500" value="1000"/>\n'
                    '</HealthData>\n')
        os.makedirs(os.path.join(src, "workout-routes"))
        with open(os.path.join(src, "workout-routes", "route_2024-03-10.gpx"), "w") as f:
            f.write("<gpx/>")
        dst = os.path.join(self.work, "out")
        rep = run(src, dst)
        with open(os.path.join(dst, "export.xml"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("<!DOCTYPE HealthData [", text)
        self.assertRegex(text, r'DateOfBirth="\d{4}-01-01"')
        self.assertNotIn("Robin", text)
        self.assertRegex(text, r'sourceName="[A-Z][a-z]+’s Apple Watch"')
        (left, why), = rep["left_out"]   # named by its new name: the old one can hold a date or a name
        self.assertRegex(left, r"^workout-routes/route_\d{4}-\d\d-\d\d\.gpx$")
        self.assertNotIn("2024-03-10", left)
        self.assertIn("location track", why)
        self.assertFalse(os.path.exists(os.path.join(dst, "workout-routes")))
        self.assertEqual(reg.run(reg.files_in(dst), name="apple-health")["warnings"], [])


# (#1240) made-up names that are nobody's, for the samples below
ZQ = ["Zebulon", "Quackenbush", "Wilhelmina", "Ostrander", "Thaddeus", "Fothergill", "Philomena", "Gruenwald"]


class PublicSamples(unittest.TestCase):
    """A name or record number a sample people post publicly still held (#1240)."""
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="anonymise-test-")
        self.addCleanup(shutil.rmtree, self.work, True)

    def copy(self, files, **kw):
        """Anonymise {rel: text} as a folder; ({rel: text} of the copy, with its paths under "(file names)", the
        report, its text)."""
        src = os.path.join(self.work, "export")
        for rel, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(src, rel)), exist_ok=True)
            with open(os.path.join(src, rel), "w", encoding="utf-8", newline="") as f:
                f.write(body)
        dst = os.path.join(self.work, "copy")
        rep = run(src, dst, **kw)
        got = list(texts(dst))
        out = dict(got)   # each file's text (yielded after its path)
        out["(file names)"] = "\n".join(sorted({rel for rel, _ in got}))
        return out, rep, rep["_report"].text(dst)

    def assertNoneLeft(self, out, words=ZQ):
        for rel, text in out.items():
            for w in words:
                self.assertIsNone(re.search(rf"(?i){re.escape(w)}", text), f"{w!r} is still in {rel}")

    def test_a_card_or_claims_download_keeps_no_name_and_says_what_it_kept(self):   # #1240.1
        """A card's or bank's activity download and an insurer's claims list: the cardholder in every row, the payee,
        the member and a child under For and Family Member, the doctor under Seen By, and a line above the header
        naming the member. Each such column is a person's, and replaced; a column the tool can't classify, and each
        line above the header, are named in the report (never what they hold)."""
        card = ("Date,Description,Card Member,Account #,Amount,Paid to\r\n"
                "11/02/2026,Zelle payment to Wilhelmina Ostrander,ZEBULON QUACKENBUSH,-71004,25.00,Wilhelmina Ostrander\r\n"
                "11/05/2026,Corner store,ZEBULON QUACKENBUSH,-71004,8.10,Corner store\r\n")
        claims = ("Claims for Zebulon Quackenbush\n"
                  "Date of Service,Seen By,For,Family Member,Billed,Category\n"
                  "11/03/2026,Dr. Thaddeus Fothergill,Zebulon Quackenbush,Philomena Quackenbush,120.00,Office visit\n"
                  "11/04/2026,Dr. Thaddeus Fothergill,Philomena Gruenwald,Philomena Gruenwald,80.00,Office visit\n")
        out, rep, said = self.copy({"activity.csv": card, "claims.csv": claims})
        self.assertNoneLeft(out)
        self.assertIn(("activity.csv", 'column "Description"'), [tuple(x) for x in rep["kept_cells"]])
        self.assertIn(("claims.csv", "line 1"), [tuple(x) for x in rep["kept_cells"]])
        self.assertIn(("claims.csv", 'column "Category"'), [tuple(x) for x in rep["kept_cells"]])
        self.assertNotIn(("activity.csv", 'column "Amount"'), [tuple(x) for x in rep["kept_cells"]], "numbers only: nothing to read")
        self.assertIn('activity.csv: column "Description"', said)
        self.assertIn("claims.csv: line 1", said)
        for w in ZQ + ["Zelle", "Corner store", "Office visit"]:
            self.assertNotIn(w.lower(), said.lower(), "the report names columns and lines, never what they hold")

    def test_a_ccda_keeps_no_policy_holder_agent_health_system_or_member_id(self):   # #1240.2
        """A C-CDA names the policy holder and a healthcare agent under playingEntity, the health system in an id's
        assigningAuthorityName, and the member ID in its Insurance table alone: none kept. A place's name is still
        replaced as an organisation's, and an allergy's substance kept."""
        doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<ClinicalDocument xmlns="urn:hl7-org:v3">\n'
               '  <id root="2.16.840.1.113883.19.5.1" extension="TEST-1240-2" assigningAuthorityName="Ostrander Valley Health System"/>\n'
               '  <recordTarget><patientRole><id extension="000777" root="2.16.840.1.113883.19.5.2"/>\n'
               '    <patient><name><given>Thaddeus</given><family>Fothergill</family></name></patient></patientRole></recordTarget>\n'
               '  <component><structuredBody>\n'
               '    <component><section><title>Insurance</title>\n'
               '      <text><table><thead><tr><th>Payer</th><th>Member ID</th><th>Relationship</th></tr></thead>\n'
               '        <tbody><tr><td>Lakeshore Health Plan</td><td>48291</td><td>Dependent</td></tr></tbody></table></text>\n'
               '      <entry><act classCode="ACT" moodCode="EVN"><entryRelationship typeCode="COMP"><act classCode="ACT" moodCode="EVN">\n'
               '        <participant typeCode="HLD"><participantRole><id root="2.16.840.1.113883.19.5.3" extension="MB-1240"/>\n'
               '          <playingEntity><name>Zebulon Quackenbush</name></playingEntity></participantRole></participant>\n'
               '      </act></entryRelationship></act></entry></section></component>\n'
               '    <component><section><title>Advance directives</title>\n'
               '      <entry><observation classCode="OBS" moodCode="EVN">\n'
               '        <participant typeCode="CST"><participantRole classCode="AGNT">\n'
               '          <playingEntity><name>Wilhelmina Ostrander</name></playingEntity></participantRole></participant>\n'
               '        <participant typeCode="LOC"><participantRole classCode="SDLOC"><playingEntity classCode="PLC"><name>Gruenwald Family Practice</name></playingEntity></participantRole></participant>\n'
               '        <participant typeCode="CSM"><participantRole classCode="MANU"><playingEntity classCode="MMAT"><name>Penicillin G</name></playingEntity></participantRole></participant>\n'
               '      </observation></entry></section></component>\n'
               '  </structuredBody></component>\n</ClinicalDocument>\n')
        out, rep, said = self.copy({"summary.xml": doc})
        self.assertNoneLeft(out)
        self.assertNotIn("48291", out["summary.xml"], "the member ID in the Insurance table")
        self.assertIn("Penicillin G", out["summary.xml"], "a substance is no person")
        self.assertIn("Family Practice", out["summary.xml"])
        self.assertIn("Health System", out["summary.xml"], "the health system's kind of name kept, as an organisation's")

    def test_an_apple_health_export_keeps_no_name_in_its_sources_or_device_numbers(self):   # #1240.3
        """A phone set to French or German names itself "iPhone de Zebulon", a watch may carry both names
        ("Zebulon Quackenbush's Apple Watch"), and a device's Bluetooth address and UDI serial are in its device field:
        none kept, and the sample still reads as Apple Health's."""
        rec = (' <Record type="HKQuantityTypeIdentifierStepCount" sourceName="{}" unit="count" device="{}"'
               ' startDate="2024-03-09 10:00:00 -0500" endDate="2024-03-09 10:10:00 -0500" value="1000"/>\n')
        dev = ("&lt;&lt;HKDevice: 0x283f1c0e0&gt;, name:{}, manufacturer:Apple Inc., model:Watch, hardware:Watch6,1, "
               "software:10.1, localIdentifier:C8:3F:26:AB:12:9F, UDIDeviceIdentifier:(01)00888234567891(21)SN99887766&gt;")
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="fr_FR">\n'
               ' <ExportDate value="2024-03-13 09:00:00 +0100"/>\n <Me HKCharacteristicTypeIdentifierDateOfBirth="1980-04-02"/>\n' +
               rec.format("iPhone de Zebulon", dev.format("iPhone de Zebulon")) +
               rec.format("Wilhelmina Ostrander’s Apple Watch", dev.format("Apple Watch von Wilhelmina")) +
               rec.format("Thaddeus Fothergill\'s Apple Watch", dev.format("Thaddeus Fothergill\'s Apple Watch")) +
               "</HealthData>\n")
        out, rep, said = self.copy({"apple_health_export/export.xml": xml})
        text = out["apple_health_export/export.xml"]
        self.assertNoneLeft(out)
        for s in ("C8:3F:26:AB:12:9F", "00888234567891", "SN99887766"):
            self.assertNotIn(s, text, "a device's own numbers")
        self.assertRegex(text, r'sourceName="iPhone de [A-Z][a-z]+"')
        self.assertRegex(text, r'sourceName="[A-Z][a-z]+ [A-Z][a-z]+’s Apple Watch"')
        self.assertIn("manufacturer:Apple Inc., model:Watch, hardware:Watch6,1, software:10.1", text)
        self.assertEqual(reg.run(reg.files_in(os.path.join(self.work, "copy")), name="apple-health")["warnings"], [])

    def test_a_known_name_or_number_joined_to_something(self):   # #1240.4
        """Epic names a download's folder for the first name (IHE_XDM/Zebulon1/), a portal names a file for the whole
        name (ZebulonQuackenbush_CCD.xml) or the record number (00918273.xml), and a table says "Zebulon's" or ends a
        sentence with the number: each replaced as the name or number is elsewhere."""
        doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<ClinicalDocument xmlns="urn:hl7-org:v3">\n'
               '  <recordTarget><patientRole><id extension="00918273" root="2.16.840.1.113883.19.5.2"/>\n'
               '    <patient><name><given>Zebulon</given><family>Quackenbush</family></name></patient></patientRole></recordTarget>\n'
               '  <component><structuredBody><component><section><title>Results</title>\n'
               '    <text><table><tbody><tr><td>Zebulon\'s results, record 00918273.</td><td>Zebulon’s, 00918273, Quackenbush\'s</td></tr>'
               '</tbody></table></text>\n'
               '  </section></component></structuredBody></component>\n</ClinicalDocument>\n')
        out, rep, said = self.copy({"IHE_XDM/Zebulon1/DOC0001.XML": doc, "ZebulonQuackenbush_CCD.xml": doc,
                                    "00918273.xml": doc, "zebulon_quackenbush-labs.xml": doc})
        self.assertEqual(len(out) - 1, 4, "four files")
        self.assertNoneLeft(out)
        for rel, text in out.items():
            self.assertNotIn("918273", text, rel)

    def test_a_device_named_with_accents_or_a_scandinavian_genitive(self):   # #1240.3, review round 1
        """A phone set to French, Spanish, German or a Scandinavian language: accented names ("iPhone de Émilie",
        "Zoë's Apple Watch", "Apple Watch von Jürgen") lose every letter of the name, and the genitive without an
        apostrophe ("Zebulons iPhone") loses the name too, in a source and in a device's name: field."""
        an = A.Anonymiser(seed=SEED)
        cases = {"iPhone de Émilie": r"iPhone de [A-Z][a-z]+", "Zoë's Apple Watch": r"[A-Z][a-z]+'s Apple Watch",
                 "Søren's iPhone": r"[A-Z][a-z]+'s iPhone", "iPhone de José": r"iPhone de [A-Z][a-z]+",
                 "Apple Watch von Jürgen": r"Apple Watch von [A-Z][a-z]+", "Zebulons iPhone": r"[A-Z][a-z]+s iPhone",
                 "Wilhelminas Apple Watch": r"[A-Z][a-z]+s Apple Watch", "Ångströms iPad": r"[A-Z][a-z]+s iPad",
                 "iPhone de José Ramírez": r"iPhone de [A-Z][a-z]+ [A-Z][a-z]+"}
        dev = "<<HKDevice: 0x283f1c0e0>, name:{}, manufacturer:Apple Inc., model:iPhone, hardware:iPhone12,1, software:17.1>"
        for pass_ in (1, 2):
            for name, want in cases.items():
                got, inside = an.device(name), an.device(dev.format(name))
                if pass_ == 2:
                    self.assertRegex(got, rf"^{want}$", name)
                    self.assertIn(f"name:{got},", inside, name)
                    self.assertTrue(got.isascii(), f"{name!r}: no letter of it left ({got!r})")
            if pass_ == 1:
                an.finish_collecting()
                an.cache = {}
        self.assertEqual(an.device("Health"), "Health", "an app's name is no person's")
        self.assertEqual(an.device("My iPhone"), "My iPhone")

    def test_a_device_name_with_a_comma_or_a_double_space_keeps_no_letter_of_the_owner(self):
        """A device's name: field is read up to the next field, not the first comma ("Robin, Ellis's iPhone"), and a
        double space inside the owner's name leaves no initial behind."""
        an = A.Anonymiser(seed=SEED)
        dev = "<<HKDevice: 0x283f1c0e0>, name:{}, manufacturer:Apple Inc., model:iPhone, hardware:iPhone12,1, software:17.1>"
        for pass_ in (1, 2):
            for name in ("Robin, Ellis\u2019s iPhone", "Robin, Ellis's iPhone"):
                got = an.device(dev.format(name))
                if pass_ == 2:
                    self.assertNotIn("Ellis", got, got)
                    self.assertNotIn("Robin", got, got)
                    self.assertIn("manufacturer:Apple Inc.", got)
            for name, want in (("Robin  Ellis's iPhone", r"[A-Z][a-z]+ [A-Z][a-z]+'s iPhone"),
                               ("iPhone de Robin  Ellis", r"iPhone de [A-Z][a-z]+ [A-Z][a-z]+")):
                for got in (an.device(name), an.device(dev.format(name))):
                    if pass_ == 2:
                        self.assertRegex(got, want if got == an.device(name) else r"name:" + want.replace("^", ""), (name, got))
                        self.assertNotIn("Robin", got)
                        self.assertNotIn("Ellis", got)
                        self.assertNotRegex(got, r"\b[RE][A-Z][a-z]", got)
            if pass_ == 1:
                an.finish_collecting()
                an.cache = {}

    def test_a_known_accented_name_joined_to_something(self):   # #1240.4, review round 1
        doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<ClinicalDocument xmlns="urn:hl7-org:v3">\n'
               '  <recordTarget><patientRole><id extension="00918273" root="2.16.840.1.113883.19.5.2"/>\n'
               '    <patient><name><given>José</given><family>Ramírez</family></name></patient></patientRole></recordTarget>\n'
               '  <component><structuredBody><component><section><title>Results</title>\n'
               '    <text><table><tbody><tr><td>José\'s results</td><td>Ramírez</td></tr></tbody></table></text>\n'
               '  </section></component></structuredBody></component>\n</ClinicalDocument>\n')
        out, rep, said = self.copy({"IHE_XDM/José1/DOC0001.XML": doc, "JoséRamírez_CCD.xml": doc})
        self.assertNoneLeft(out, ["José", "Ramírez", "Jos", "mírez"])
        self.assertTrue(out["(file names)"].isascii(), out["(file names)"])


def b64(s):
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def unpacked(root):
    """Every file's text under root, zips unpacked, and every base64 run in it decoded too: what a reader of the copy
    can get at, not only what a search of it finds."""
    out = []
    for _, t in texts(root):
        out.append(t)
        for m in re.finditer(r"[A-Za-z0-9+/]{16,}={0,2}", t):
            try:
                out.append(base64.b64decode(m.group(), validate=True).decode("utf-8"))
            except ValueError:
                pass
    return "\n".join(out)


# A fictional patient whose details hide where the tool didn't look (#1203): the adversarial fixtures below.
WHO = {"surname": "Pomfrey", "given": "Thaddeus", "mrn": "00736152", "ssn": "612-44-9031", "dob": "19810317",
       "dob_us": "3/17/1981", "email": "thad.pomfrey@mail.example", "email2": "tpomfrey81@mail.example",
       "phone": "5035550188", "doctor": "Wolstenholme"}


class Markup(unittest.TestCase):
    """Notes and attached documents that hold HTML or XML keep nothing inside their tags (#1203, 1)."""

    HTML = ('<html><head><meta name="patient" content="Thaddeus R Pomfrey"><title>Visit note</title></head><body>'
            '<!-- printed for POMFREY,THADDEUS R MRN 00736152 -->'
            '<div data-mrn="00736152" title="DOB 3/17/1981"><p>Seen today for follow-up.</p>'
            '<a href="mailto:thad.pomfrey@mail.example">mail</a> <a href="tel:+15035550188">call</a>'
            '<img alt="Wolstenholme signature" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAE"></div>'
            '</body></html>')
    CCD = ('<?xml version="1.0"?><ClinicalDocument xmlns="urn:hl7-org:v3"><effectiveTime value="20261128093012-0800"/>'
           '<recordTarget><patientRole><id root="1.2.840.114350.1.13.77.2.7.5.737384.14" extension="00736152"/>'
           '<id root="2.16.840.1.113883.4.1" extension="612-44-9031"/><telecom value="tel:+1-503-555-0188"/><patient>'
           '<name><given>Thaddeus</given><family>Pomfrey</family></name><birthTime value="19810317"/></patient>'
           '</patientRole></recordTarget></ClinicalDocument>')
    PLAIN = "On Sep 14, 2026 Thaddeus Pomfrey <tpomfrey81@mail.example> wrote:\n> see you then"
    BARE = "<p>Your glucose was <60 on 9/14. Thaddeus, please call Dr. Wolstenholme at 503-555-0188.</p>"

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="anonymise-test-")
        self.addCleanup(shutil.rmtree, self.work, True)
        self.src = os.path.join(self.work, "fhir")
        os.makedirs(os.path.join(self.src, "letters"))

        def att(ct, body):
            return {"attachment": {"contentType": ct, "data": b64(body)}}
        bundle = {"resourceType": "Bundle", "type": "searchset", "entry": [
            {"resource": {"resourceType": "Patient", "id": "pt1", "birthDate": "1981-03-17",
                          "identifier": [{"system": "urn:oid:1.2.3", "value": "00736152"}],
                          "name": [{"family": "Pomfrey", "given": ["Thaddeus"]}],
                          "telecom": [{"system": "phone", "value": "503-555-0188"}]}},
            {"resource": {"resourceType": "Observation", "id": "o1", "status": "final", "code": {"text": "Glucose"},
                          "category": [{"coding": [{"code": "laboratory"}]}], "subject": {"reference": "Patient/pt1"},
                          "effectiveDateTime": "2026-09-14T10:15:00-07:00",
                          "valueQuantity": {"value": 58, "unit": "mg/dL"}}},
            {"resource": {"resourceType": "DocumentReference", "id": "d1", "status": "current",
                          "subject": {"reference": "Patient/pt1"}, "date": "2026-09-14T18:02:11Z",
                          "content": [att("text/html", self.HTML), att("application/xml", self.CCD),
                                      att("text/xml; charset=utf-8", self.CCD), att("text/plain", self.PLAIN)]}},
            {"resource": {"resourceType": "DiagnosticReport", "id": "r1", "status": "final", "code": {"text": "Glucose"},
                          "subject": {"reference": "Patient/pt1"}, "effectiveDateTime": "2026-09-14",
                          "presentedForm": [{"contentType": "text/html", "data": b64(self.BARE)}],
                          "text": {"status": "generated", "div": '<div xmlns="http://www.w3.org/1999/xhtml" '
                                   'title="Thaddeus Pomfrey MRN 00736152"><!-- DOB 3/17/1981 -->Seen for glucose '
                                   'follow up today in clinic.</div>'}}}]}
        with open(os.path.join(self.src, "patient-everything.json"), "w", encoding="utf-8") as f:
            json.dump(bundle, f, indent=1)
        with open(os.path.join(self.src, "letters", "letter.html"), "w", encoding="utf-8") as f:
            f.write(self.HTML)

    def assert_clean(self, text):
        for k, v in WHO.items():
            self.assertNotIn(v, text, f"the {k} is still in the copy")
        self.assertIsNone(re.search(r"(?i)pomfrey|thaddeus|wolstenholme|00736152", text))
        self.assertNotIn("iVBORw0KGgo", text, "an inline picture is still in the copy")
        self.assertNotIn("<!--", text)

    def test_notes_with_markup_keep_nothing_inside_their_tags(self):
        dst = os.path.join(self.work, "out")
        rep = run(self.src, dst)
        self.assert_clean(unpacked(dst))
        self.assertEqual(reg.match(reg.files_in(dst))["importer"].NAME, "fhir")
        with open(os.path.join(dst, "patient-everything.json"), encoding="utf-8") as f:
            copy = {e["resource"]["resourceType"]: e["resource"] for e in json.load(f)["entry"]}
        self.assertEqual(copy["DiagnosticReport"]["text"]["div"],
                         '<div xmlns="http://www.w3.org/1999/xhtml">Text removed.</div>', "a FHIR narrative is still a div")
        bodies = [base64.b64decode(c["attachment"]["data"]).decode() for c in copy["DocumentReference"]["content"]]
        self.assertEqual(bodies[0], "<html>Text removed.</html>")
        self.assertIn("Document removed by anonymise.py", bodies[1], "an XML document is replaced as a document")
        self.assertIn("Document removed by anonymise.py", bodies[2])
        self.assertEqual(bodies[3], "Text removed.")
        self.assertEqual(rep["changed"]["documents replaced"], 2)
        with open(os.path.join(dst, "letters", "letter.html"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "<html>Text removed.</html>")

    def test_kept_notes_lose_comments_and_pictures_and_are_listed(self):
        dst = os.path.join(self.work, "out")
        rep = run(self.src, dst, notes="scrub")
        text = unpacked(dst)
        self.assertNotIn("iVBORw0KGgo", text)
        self.assertNotIn("<!--", text)
        for v in ("00736152", "612-44-9031", "19810317", "thad.pomfrey@mail.example", "Pomfrey"):
            self.assertNotIn(v, text)
        said = rep["_report"].text(dst)
        self.assertIn("hold markup (HTML or XML)", said)
        self.assertIn("letter.html", said.split("hold markup")[1])

    def test_a_data_address_in_a_url_field_and_links_in_xml(self):
        html = '<html><!-- POMFREY,THADDEUS MRN 00736152 --><p title="DOB 3/17/1981">Mr. Pomfrey</p></html>'
        bundle = {"resourceType": "Bundle", "type": "collection", "entry": [
            {"resource": {"resourceType": "Patient", "id": "p1", "name": [{"family": "Pomfrey", "given": ["Thaddeus"]}],
                          "birthDate": "1981-03-17", "photo": [{"contentType": "image/png",
                                                                "url": "data:image/png;base64," + b64("A FACE")}]}},
            {"resource": {"resourceType": "DocumentReference", "id": "d1", "status": "current", "content": [
                {"attachment": {"contentType": "text/html", "url": "data:text/html;base64," + b64(html)}}]}}]}
        src = os.path.join(self.work, "two")
        os.makedirs(src)
        with open(os.path.join(src, "bundle.json"), "w", encoding="utf-8") as f:
            json.dump(bundle, f)
        with open(os.path.join(src, "ccd.xml"), "w", encoding="utf-8") as f:
            f.write('<?xml version="1.0"?><ClinicalDocument xmlns="urn:hl7-org:v3"><recordTarget><patientRole>'
                    '<patient><name><given>Thaddeus</given><family>Pomfrey</family></name></patient></patientRole>'
                    '</recordTarget><component><section><text><linkHtml href="mailto:thad.pomfrey@mail.example">'
                    'mail</linkHtml><linkHtml href="https://portal.example/v?mrn=00736152&amp;dob=1981-03-17">v'
                    '</linkHtml><content ID="n1">x</content><linkHtml href="#n1">see</linkHtml></text></section>'
                    '</component></ClinicalDocument>')
        for notes in ("replace", "scrub"):
            dst = os.path.join(self.work, "out-" + notes)
            run(src, dst, notes=notes)
            with open(os.path.join(dst, "bundle.json"), encoding="utf-8") as f:
                copy = json.load(f)["entry"]
            self.assertEqual(copy[0]["resource"]["photo"][0]["url"], "data:,")
            self.assertEqual(copy[1]["resource"]["content"][0]["attachment"]["url"], "data:,")
            with open(os.path.join(dst, "ccd.xml"), encoding="utf-8") as f:
                xml = f.read()
            for v in ("thad.pomfrey", "00736152", "1981-03-17"):
                self.assertNotIn(v, xml)
            self.assertIn('href="#n1"', xml, "a link inside the document is kept")


class DateShift(unittest.TestCase):
    """No real date is left beside its moved twin, where the shift could be read off the copy (#1203, 2): file names,
    Unix times under any key, dates before a full stop or joined by underscores, birth dates under keys of their own."""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="anonymise-test-")
        self.addCleanup(shutil.rmtree, self.work, True)

    def write(self, rel, text):
        p = os.path.join(self.work, "in", *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def test_a_short_letter_with_commas_in_a_txt_is_removed_not_read_as_a_table(self):   # #1528
        letter = ("Dear Mr Pomfrey,\nYour glucose was low, so please call Dr. Wolstenholme\n"
                  "and bring your medicines, as we said,\nOn Thursday, Nurse Rowan Ellis will ring,\n"
                  "Kind regards, Ellis Rowan\n")
        self.write("letter.txt", letter)
        self.write("table.txt", "Date;Test;Result\n2026-09-14;Glucose;5.4\n2026-09-15;Glucose;5.6\n")
        self.write("commas.txt", "Date,Test,Result\n2026-09-14,Glucose,5.4\n2026-09-15,Glucose,5.6\n")
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        with open(os.path.join(self.work, "out", "letter.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), "Text removed.")
        with open(os.path.join(self.work, "out", "table.txt"), encoding="utf-8") as f:
            self.assertIn("Glucose", f.read(), "a semicolon table is still read as one")
        with open(os.path.join(self.work, "out", "commas.txt"), encoding="utf-8") as f:
            self.assertIn("Glucose", f.read(), "so is a comma table with a header of three columns")

    def test_a_content_type_that_is_not_a_string_finishes_and_writes_a_copy(self):   # #1530
        for ct in ({"coding": "pdf"}, ["text/plain"], 5, None):
            self.assertIsNone(A.media_kind(ct), ct)
        self.write("doc.json", json.dumps({"resourceType": "DocumentReference", "date": "2026-11-28", "content": [
            {"attachment": {"contentType": {"coding": "pdf"}, "data": b64("Seen by Dr Wolstenholme"),
                            "url": "Binary/abc123"}}]}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        with open(os.path.join(self.work, "out", "doc.json")) as f:
            self.assertNotIn(b64("Seen by Dr Wolstenholme"), f.read(), "the document's data isn't kept")

    CCD_TABLE = ('<?xml version="1.0"?><ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                 '<component><structuredBody><component><section><templateId root="2.16.840.1.113883.10.20.22.2.3.1"/>'
                 '<title>Results</title><text><table><thead><tr><th>Test</th><th>Value</th><th>Range</th></tr></thead><tbody>'
                 '<tr><td ID="res-ldl">LDL cholesterol</td><td>131.5 mg/dL</td><td ID="rng-ldl">&lt; 100 mg/dL</td></tr>'
                 '<tr><td ID="res-bp">Blood pressure</td><td>148/92 mmHg</td><td ID="rng-bp">90/60 - 120/80</td></tr>'
                 '<tr><td>Troponin</td><td>0.8 ng/mL</td><td ID="rng-t">&lt;0.4 ng/mL</td></tr>'
                 '</tbody></table></text><entry><observation classCode="OBS" moodCode="EVN">'
                 '<code code="2089-1"/><value xsi:type="PQ" value="131.5" unit="mg/dL"/></observation></entry>'
                 '</section></component></structuredBody></component></ClinicalDocument>')

    def test_jitter_also_moves_the_values_in_a_ccda_narrative_table(self):   # #1594
        self.write("ccd.xml", self.CCD_TABLE)
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        with open(os.path.join(self.work, "out", "ccd.xml"), encoding="utf-8") as f:
            plain = f.read()
        self.assertIn("131.5 mg/dL", plain, "without --jitter the narrative is as it was")
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out2"), jitter=20)
        with open(os.path.join(self.work, "out2", "ccd.xml"), encoding="utf-8") as f:
            out = f.read()
        self.assertNotIn("131.5", out, "neither the narrative value nor the coded one stays")
        self.assertNotIn("148/92", out)
        coded = re.search(r'<value xsi:type="PQ" value="([\d.]+)" unit="mg/dL"', out).group(1)
        self.assertIn(f"<td>{coded} mg/dL</td>", out, "the narrative shows the value the entry holds")
        self.assertIn("&lt; 100 mg/dL", out, "a reference range is kept")
        self.assertIn("&lt;0.4 ng/mL", out, "a one-sided range under an id of its own is kept")
        self.assertIn("90/60 - 120/80", out)
        bp = re.search(r"<td>(\d+)/(\d+) mmHg</td>", out)
        self.assertTrue(bp and 148 * 0.8 <= int(bp.group(1)) <= 148 * 1.2 and 92 * 0.8 <= int(bp.group(2)) <= 92 * 1.2, out)

    def test_a_letter_with_a_tab_semicolons_or_an_address_line_is_removed_whatever_its_delimiter(self):   # #1528
        letters = {
            "addr.txt": "Re: John Smith, 12 High St, Leeds\nDear John,\nYour glucose was low, please call us.\nRegards, Ellis\n",
            "tab.txt": "Dear Mr Pomfrey,\nYour glucose was low, please call us on Thursday morning.\nRegards\tEllis Rowan\n",
            "semi.txt": ("Dear Mr Pomfrey; thank you for coming in.\nYour glucose was low; please call us on Thursday.\n"
                         "We will ring you; bring your medicines.\nRegards; Ellis Rowan\n"),
        }
        for name, t in letters.items():
            self.write(name, t)
        self.write("table.txt", "Date\tTest\tResult\n2026-09-14\tGlucose\t5.4\n2026-09-15\tGlucose\t5.6\n")
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        for name in letters:
            with open(os.path.join(self.work, "out", name), encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "Text removed.", name)
        with open(os.path.join(self.work, "out", "table.txt"), encoding="utf-8") as f:
            self.assertIn("Glucose", f.read())

    def test_jitter_moves_every_number_in_a_narrative_cell_and_keeps_a_range_whole(self):   # #1594
        ccd = self.CCD_TABLE.replace("</tbody>", (
            '<tr><td>Hemoglobin</td><td>13.2 g/dL (previously 12.9)</td><td ID="rng-hgb">4.9 - 5.1</td></tr>'
            '<tr><td>Troponin</td><td>H 14.1</td><td>5.2 - 5.8</td></tr>'
            '<tr><th>K 4.7 mmol/L</th><td>x</td><td>y</td></tr></tbody>')).replace(
            "<th>Range</th>", "<th>Ref range</th>")
        self.write("ccd.xml", ccd)
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"), jitter=20)
        with open(os.path.join(self.work, "out", "ccd.xml"), encoding="utf-8") as f:
            out = f.read()
        for real in ("13.2", "12.9", "14.1", "4.7 mmol"):
            self.assertNotIn(real, out)
        self.assertIn("4.9 - 5.1", out, "a range is kept whole")
        self.assertIn("5.2 - 5.8", out, "under a range heading, both ends are kept")

    def test_an_attachment_title_data_or_url_that_is_not_a_string_is_dropped(self):   # #1530
        self.write("doc.json", json.dumps({"resourceType": "DocumentReference", "date": "2026-11-28", "content": [
            {"attachment": {"contentType": "text/plain", "title": {"x": "Pomfrey letter"}, "data": ["UG9tZnJleQ=="],
                            "url": {"v": "Binary/Pomfrey"}}}]}))
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        with open(os.path.join(self.work, "out", "doc.json")) as f:
            att = json.load(f)["content"][0]["attachment"]
        for k in ("title", "data", "url"):
            self.assertNotIn(k, att)

    def test_jitter_moves_the_number_beside_a_date_in_a_narrative_cell_and_the_date_too(self):   # #1594
        cells = ["7.7 mmol/L on 2026-09-14", "141 mmol/L, 3 Oct", "13.2 g/dL (2026-09-14)", "Sep 14 2026: 5.4"]
        rows = "".join(f"<tr><td>Test</td><td>{c}</td></tr>" for c in cells)
        self.write("ccd.xml", self.CCD_TABLE.replace("</tbody>", rows + "</tbody>"))
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        run(os.path.join(self.work, "in"), os.path.join(self.work, "out"), jitter=20)
        with open(os.path.join(self.work, "out", "ccd.xml"), encoding="utf-8") as f:
            out = f.read()
        for real in ("7.7 mmol", "141 mmol", "13.2 g/dL", "2026-09-14", "3 Oct", "5.4", "Sep 14"):
            self.assertNotIn(real, out)
        self.assertRegex(out, r"<td>[\d.]+ mmol/L on \d{4}-\d\d-\d\d</td>")
        self.assertRegex(out, r"<td>\d+ mmol/L, \d{1,2} [A-Z][a-z]{2}</td>")
        self.assertRegex(out, r"<td>[\d.]+ g/dL \(\d{4}-\d\d-\d\d\)</td>")

    def test_file_names_and_times_move_with_the_records(self):
        self.write("Bank4471_Activity_20261128.CSV", "Posting Date,Description,Amount\n11/03/2026,PHARMACY,-12.50\n")
        self.write("CCD_20261128.xml", '<?xml version="1.0"?><?generator made="2026-11-28T09:30:12"?>'
                   '<Export><made>2026-11-28</made></Export>')
        for n in ("labs_11_28_2026.csv", "Summary_28Nov2026.csv", "report.2026-11-28.csv", "labs.11.28.2026.csv",
                  "lab-results-11-28-2026.csv", "Visit-Summary-Nov-28-2026.csv", "labs-28-Nov-2026.csv",
                  "scan-2026-11-28T093012.csv", "report-2026-11-28a.csv"):
            self.write("more/" + n, "Date,Test,Value\n11/28/2026,Glucose,98\n")
        self.write("Summary_Nov_28_2026/notes_2026_11_28.json", json.dumps({
            "t": "2026-11-10T08:15", "at": 1794298512, "changed": 1794300000.5, "ts": "1794298512",
            "lastSeen": 1794298512000, "createdOn": 1794298512, "size": 1794298512, "value": 1794298512,
            "note": "Seen 20260914. Next on Sep_14_2026. Filed under 00736152, call 5035550188."}))
        dst = os.path.join(self.work, "out")
        rep = run(os.path.join(self.work, "in"), dst, notes="scrub")
        off = rep["offset_days"]
        moved = lambda y, m, d: date(y, m, d) + timedelta(days=off)
        names = sorted(os.path.relpath(os.path.join(d, n), dst) for d, _, ns in os.walk(dst) for n in ns)
        self.assertIn(f"Bank4471_Activity_{moved(2026, 11, 28):%Y%m%d}.CSV", names)
        self.assertIn(f"CCD_{moved(2026, 11, 28):%Y%m%d}.xml", names)
        nov28 = moved(2026, 11, 28)
        folder = f"Summary_{nov28:%b}_{nov28:%d}_{nov28:%Y}"
        self.assertIn(os.path.join(folder, f"notes_{nov28:%Y_%m_%d}.json"), names)
        m, d, y, b = f"{nov28:%m}", f"{nov28:%d}", f"{nov28:%Y}", f"{nov28:%b}"
        for n in (f"labs_{m}_{d}_{y}.csv", f"Summary_{d}{b}{y}.csv", f"report.{y}-{m}-{d}.csv", f"labs.{m}.{d}.{y}.csv",
                  f"lab-results-{m}-{d}-{y}.csv", f"Visit-Summary-{b}-{d}-{y}.csv", f"labs-{d}-{b}-{y}.csv"):
            self.assertIn(os.path.join("more", n), names)
        self.assertIn(os.path.join("more", f"report-{y}-{m}-{d}a.csv"), names)
        self.assertTrue(any(n.startswith(os.path.join("more", f"scan-{y}-{m}-{d}T")) for n in names), names)
        for n in names:   # a date that runs on into a letter moves too, and its year spoils no other date
            self.assertNotIn("11-28", n)
        text = "\n".join(t for _, t in texts(dst))
        for real in ("20261128", "2026-11-28", "Nov_28_2026", "2026_11_28", "20260914", "Sep_14_2026", "00736152",
                     "5035550188", "11_28", "11-28", "11.28", "28Nov", "Nov-28", "28-Nov"):
            self.assertNotIn(real, text)
        with open(os.path.join(dst, folder, f"notes_{nov28:%Y_%m_%d}.json"), encoding="utf-8") as f:
            j = json.load(f)
        s = off * 86400
        self.assertEqual(j["t"], f"{moved(2026, 11, 10)}T08:15")
        self.assertEqual((j["at"], j["changed"], j["ts"]), (1794298512 + s, 1794300000.5 + s, str(1794298512 + s)))
        self.assertEqual((j["lastSeen"], j["createdOn"]), (1794298512000 + s * 1000, 1794298512 + s),
                         "a time under any key moves, so t - at can't give the shift")
        self.assertEqual((j["size"], j["value"]), (1794298512, 1794298512), "a size or a value isn't a time")
        self.assertIn(f"Seen {moved(2026, 9, 14):%Y%m%d}.", j["note"])

    def test_numbers_that_are_dates_and_numbers_that_are_not(self):
        an = A.Anonymiser(seed=SEED)
        an.finish_collecting()
        out = an.json_doc({"claims": [{"date": 20261128, "amount": 310.0}], "snomed": 1119302008, "code": 1119302008,
                           "coding": [{"code": 1200000000}], "labs": [{"unit": "IU/mL",
                                                                       "pts": [["2026-11-28", 1200000000]]}],
                           "pts": [[1794298512, 1200000000]], "sleep": [[1794298512, 1794327312, "deep"]],
                           "samples": [1794298512000, 1794298572000, 1794298632000], "hr": [[1794298512, 98]]})
        moved = date(2026, 11, 28) + an.offset
        self.assertEqual(out["claims"][0]["date"], int(f"{moved:%Y%m%d}"), "a date held as a number moves")
        self.assertEqual((out["snomed"], out["code"], out["coding"][0]["code"]), (1119302008,) * 2 + (1200000000,),
                         "a code isn't a time")
        self.assertEqual(out["labs"][0]["pts"][0], [str(moved), 1200000000], "a value beside its time isn't one")
        self.assertEqual(out["pts"][0], [1794298512 + an.offset.days * 86400, 1200000000])
        s = an.offset.days * 86400
        self.assertEqual(out["sleep"][0], [1794298512 + s, 1794327312 + s, "deep"], "an end moves with its start")
        self.assertEqual(out["samples"], [t + s * 1000 for t in (1794298512000, 1794298572000, 1794298632000)],
                         "a run of times moves together")
        self.assertEqual(out["hr"][0], [1794298512 + s, 98])

    def test_birth_dates_under_keys_of_their_own(self):
        self.write("member.json", json.dumps({"patientDob": "1981-03-17", "member_dob": "03/17/1981",
                                              "visit": "2026-09-14", "dob": 19810317, "birthDate": 19810317}))
        self.write("card.xml", '<?xml version="1.0"?><Card><Holder dob="1981-03-17"/><PatientDOB>1981-03-17'
                   '</PatientDOB><Seen>2026-09-14</Seen></Card>')
        self.write("people.csv", "Name,Patient_DOB,Visit Date\nX,1981-03-17,2026-09-14\n")
        # fields named for a birth that hold no date are cleaned as text; a FHIR XML birthDate kept to the year
        self.write("person.xml", '<?xml version="1.0"?><Record><Person birthPlace="Pomfrey farm, call 503-555-0142" '
                   'dobSource="MRN 00918273, call 503-555-0142"><PlaceOfBirth>phone 503-555-0142</PlaceOfBirth>'
                   '<BirthCertificateNumber>00918273</BirthCertificateNumber></Person>'
                   '<Person dobNote="DOB 3/17/1981 MRN 00918273 per Dr. Featherstonehaugh"/></Record>')
        self.write("patient.xml", '<?xml version="1.0"?><Patient xmlns="http://hl7.org/fhir"><id value="p1"/>'
                   '<birthDate value="1981-03-17"/></Patient>')
        dst = os.path.join(self.work, "out")
        rep = run(os.path.join(self.work, "in"), dst)
        text = "\n".join(t for _, t in texts(dst))
        for v in ("00918273", "503-555-0142", "Featherstonehaugh"):
            self.assertNotIn(v, text)
        self.assertNotIn("1981", text)
        self.assertNotIn("03-17", text)
        self.assertNotIn("03/17", text)
        y = (date(1981, 3, 17) + timedelta(days=rep["offset_days"])).year
        self.assertEqual(text.count(f"{y}-01-01"), 5)
        self.assertEqual(text.count(f"01/01/{y}"), 1)
        self.assertEqual(text.count(f'":{y}0101'), 2, "a birth date held as a number is kept to the year")
        an = A.Anonymiser(seed=SEED)
        an.finish_collecting()
        odd = an.json_doc({"birthDate": "19781399", "dob": 19781399})   # no such month: no crash, and nothing kept
        self.assertNotIn("1399", json.dumps(odd))
        self.assertEqual(text.count(f"DOB 1/01/{y} MRN "), 1, "a birth date beside other words is kept to the year too")

    def test_a_birth_date_held_as_a_unix_time_is_kept_to_the_year(self):
        an = A.Anonymiser(seed=SEED)
        doc = {"dob": 267408000000, "birthTime": 267408000, "dateOfBirth": 267408000000, "dobF": 19780623.0,
               "dobs": [267408000], "birthYear": 1978, "birthWeight": 3400, "seen": "2026-11-28"}
        an.json_doc(doc)
        an.finish_collecting()
        out = an.json_doc(doc)
        y = (date(1978, 6, 23) + an.offset).year
        s = (date(y, 1, 1) - date(1970, 1, 1)).days * 86400
        self.assertEqual([out["dob"], out["birthTime"], out["dateOfBirth"], out["dobs"]], [s * 1000, s, s * 1000, [s]])
        self.assertEqual(out["dobF"], float(f"{y}0101"))
        self.assertEqual([out["birthYear"], out["birthWeight"]], [1978, 3400], "not a day")
        self.assertEqual(an.text("born 1978-06-23"), f"born {y}-01-01", "the same day in text, kept to the year")
        for born in (date(1967, 5, 5), date(1971, 6, 23), date(1950, 2, 1), date(1970, 2, 10)):   # milliseconds below 10^11 too
            ms = (born - date(1970, 1, 1)).days * 86400000
            an = A.Anonymiser(seed=SEED)
            doc = {"dob": ms, "birth": ms, "birthTs": ms // 1000, "birthMs": ms, "seen": "2026-11-28"}
            an.json_doc(doc)
            an.finish_collecting()
            out = an.json_doc(doc)
            s = (date((born + an.offset).year, 1, 1) - date(1970, 1, 1)).days * 86400
            ts = s if born.year != 1970 else ms // 1000   # in seconds within 115 days of 1970: kept, as the guide says
            self.assertEqual([out["dob"], out["birth"], out["birthTs"], out["birthMs"]], [s * 1000, s * 1000, ts, s * 1000],
                             born)
        an = A.Anonymiser(seed=SEED)   # .NET's empty date (0001-01-01), in ms or seconds: a placeholder, no crash
        doc = {"dob": -62135596800000, "dateOfBirth": -62135596800, "birthTime": 10 ** 13 * 9, "seen": "2026-11-28"}
        an.json_doc(doc)
        an.finish_collecting()
        self.assertEqual(an.json_doc(doc), {**doc, "seen": str(date(2026, 11, 28) + an.offset)})

    def test_a_day_and_month_alone_in_a_date_column_moves_or_is_named(self):
        cells = ["28-Nov", "27-Nov", "2-Dec", "28 nov", "28/Nov", "3 MAY", "28_Nov"]
        self.write("excel.csv", "Date,Seen\n" + "".join(f"{c},11/28/2026\n" for c in cells))
        rep = run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        with open(os.path.join(self.work, "out", "excel.csv"), encoding="utf-8") as f:
            got = [line.split(",")[0] for line in f.read().splitlines()[1:]]
        kept = [c for c, g in zip(cells, got) if c == g]
        self.assertEqual(rep["unreadable_dates"].get("excel.csv", 0), len(kept), (got, rep["unreadable_dates"]))
        self.assertEqual(kept, ["28_Nov"], got)

    def test_a_value_it_cannot_clean_is_left_out_and_the_run_finishes(self):
        self.write("a.json", json.dumps({"seen": "2026-11-28", "phone": 5035550142, "note2": "x"}))
        self.write("b.json", json.dumps({"seen": "2026-11-28"}))
        real = A.Anonymiser.phone
        A.Anonymiser.phone = lambda self, x: 1 / 0
        try:
            rep = run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        finally:
            A.Anonymiser.phone = real
        with open(os.path.join(self.work, "out", "a.json")) as f:
            out = json.load(f)
        self.assertIsNone(out["phone"])
        self.assertTrue(os.path.exists(os.path.join(self.work, "out", "b.json")))
        self.assertEqual(rep["uncleaned"], {"a.json": 1})

    def test_odd_json_shapes_are_left_out_and_the_run_finishes(self):
        self.write("doc.json", json.dumps({"resourceType": "DocumentReference", "date": "2026-11-28", "content": [
            {"attachment": {"contentType": "application/pdf", "url": "Binary/abc123", "data": None, "size": 2048}}]}))
        self.write("a.json", '{"seen": "2026-11-28", "photo": {"contentType": 5, "data": "AAAA"}, '
                             '"samples": [1e999, 1' + "0" * 400 + ']}')
        self.write("b.json", json.dumps({"seen": "2026-11-29"}))
        rep = run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        with open(os.path.join(self.work, "out", "a.json")) as f:
            self.assertIsNone(json.load(f)["samples"])
        for name in ("doc.json", "b.json"):
            self.assertTrue(os.path.exists(os.path.join(self.work, "out", name)), name)
        self.assertEqual(rep["uncleaned"], {"a.json": 1})

    def test_free_text_under_a_birth_key_is_listed_as_kept(self):
        long = "Born at 38 weeks at Tillamook General after my sister drove us from the cannery"
        self.write("p.json", json.dumps({"seen": "2026-11-28", "birthHistory": long, "birthNote": "On 6/23/1978 " + long}))
        self.write("r.xml", f'<?xml version="1.0"?><Record><BirthHistory>{long}</BirthHistory>'
                   f'<DobNote>On 6/23/1978 {long}</DobNote><Seen>2026-11-28</Seen></Record>')
        self.write("people.csv", f"Name,Birth Notes,Visit Date,DOB\nX,{long},11/28/2026,6/23/1978 {long}\n")
        rep = run(os.path.join(self.work, "in"), os.path.join(self.work, "out"))
        kept = {f"{r}: {w}" for r, w in rep["kept_text"]}
        for w in ("p.json: birthHistory", "p.json: birthNote", "r.xml: Record/BirthHistory", "r.xml: Record/DobNote",
                  "people.csv: line 2, column Birth Notes", "people.csv: line 2, column DOB"):
            self.assertIn(w, kept, "everything kept is in the report's list")

    def test_a_day_first_birth_column_beside_words(self):
        self.write("people.csv", "Name,DOB,Visit\nA,23/06/1978,28/11/2026\nB,06/07/1981 (twin),27/11/2026\n")
        self.write("labs.csv", "Date,Test,Value\n" + "".join(f"11/{d}/2026,Glucose,98\n" for d in range(13, 29)))
        dst = os.path.join(self.work, "out")
        rep = run(os.path.join(self.work, "in"), dst)
        with open(os.path.join(dst, "people.csv"), encoding="utf-8") as f:
            out = f.read()
        y = (date(1981, 7, 6) + timedelta(days=rep["offset_days"])).year
        self.assertIn(f"01/01/{y} (twin)", out, "the column's own day-first order, words or not")

    def test_a_dicom_uid_is_replaced(self):
        an = A.Anonymiser(seed=SEED)
        uid = "1.2.840.113619.2.55.3.781.20261002.468"
        doc = {"resourceType": "ImagingStudy", "id": "i1", "uid": "urn:oid:" + uid, "series": [{"uid": uid}]}
        an.json_doc(doc)
        an.finish_collecting()
        out = an.json_doc(doc)
        self.assertNotIn("20261002", json.dumps(out))
        self.assertTrue(out["uid"].startswith("urn:oid:2.25."))
        self.assertEqual(out["uid"], "urn:oid:" + out["series"][0]["uid"], "the same UID, the same made-up one")

    def test_report_and_guide_say_what_the_shift_hides(self):
        an = A.Anonymiser(seed=SEED)
        an.finish_collecting()
        an.dates("2026-01-05")
        said = an.report.text("out")
        self.assertIn("date it missed, left beside a moved one", said)
        with open(os.path.join(ROOT, "docs", "anonymising-exports.md"), encoding="utf-8") as f:
            guide = f.read()
        self.assertIn("hides exact dates from a casual reader only", guide)

    def test_report_and_guide_claim_no_more_than_it_does(self):
        """Even a run that flagged nothing lists what no run can find, and the guide says to read the copy."""
        an = A.Anonymiser(seed=SEED)
        an.finish_collecting()
        an.dates("2026-01-05")
        said = an.report.text("out")
        self.assertIn("every date it read moved back", said)
        self.assertIn("It can't find these, wherever they are, so look for them yourself:", said)
        for kind in ("didn't recognise", "dates it can't read", "web addresses", "rare diagnoses", "couldn't read"):
            self.assertIn(kind, said)
        with open(os.path.join(ROOT, "docs", "anonymising-exports.md"), encoding="utf-8") as f:
            guide = f.read()
        self.assertIn("**Read the copy itself**", guide)
        self.assertIn("a date\n  held as a number under a key that doesn't say it is a date", guide)


class OwnExport(unittest.TestCase):
    """Sanguity's own Export everything keeps no account names, addresses, real times or short member IDs, and the
    activity log is left out (#1203, 3)."""

    SECRETS = ["tpomfrey", "philippa", "203.0.113.77", "2001:db8::8a2e:370:7334", "198.51.100.23", "482915",
               "ABC-12-345", "774411", "55-1207", "Marlowe", "Pomfrey", "Bartholomew", "Wainscott", "1794298512",
               "1981-03-17", "Hawthornbank", "971-555-0177", "918273645", "541-88-2207", "Hortensia", "Thistlewood",
               "Zebulon", "Quackenbush", "Snodgrass", "Wibblethorpe", "marlowe", "Ward"]

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="anonymise-test-")
        self.addCleanup(shutil.rmtree, self.work, True)
        src = os.path.join(FIX, "sanguity", "export")
        with open(os.path.join(src, "data.json"), encoding="utf-8") as f:
            data = json.load(f)
        who = {"by": "tpomfrey", "at": 1794298512, "changed": 1794300000, "changed_by": "philippa"}
        data["journal"] = [{"id": 1, "kind": "symptom", "t": "2026-11-10T08:15", "title": "Nausea", "severity": 6,
                            "note": "After dinner.", "med": None, **who}]
        plan = {"kind": "dental", "order": "", "relation": "spouse", "start": "", "end": "", "rxbin": "", "rxpcn": "",
                "rxgroup": "", "payer": "", "website": "", "years": [], "payers": [], "card": [], "phones": [],
                "front": None, "back": None, **who}
        # a relative's and a request's names that appear nowhere else
        data["familyEntries"] = [{"id": 1, "key": "own:c10656deb0f57374", "own": True, "relation": "Mother",
                                  "name": "Hortensia Thistlewood", "conditions": [{"name": "Breast cancer"}],
                                  "note": "", **who}]
        data["requests"] = [{"id": 1, "to": "Wibblethorpe Memorial Hospital", "how": "fax", "status": "waiting",
                             "sent": "2026-11-05", "name": "Zebulon Quackenbush (maiden name Snodgrass)", "note": "",
                             **who}]
        data["insurance"] = [{**plan, "holder": "Philippa marlowe", "name": "Pemberley Dental", "member": "482915",
                              "group": "55-1207"},
                             {**plan, "kind": "medical", "holder": "Mary Ward", "name": "Marblehead Mutual",
                              "member": "ABC-12-345", "group": "774411"}]
        card = {"name": "Thaddeus Bartholomew Pomfrey", "details": {"dob": "1981-03-17", "hospital": "Lakeside General"},
                "sections": {"contacts": {"lines": [{"text": "Cordelia Wainscott (sister) 503-555-0171", "from": ""}]},
                             "details": {"lines": [{"text": "4417 Hawthornbank Lane, Portland OR 97214", "from": ""}]},
                             "insurance": {"lines": [{"text": "971-555-0177", "from": ""},
                                                     {"text": "918273645 / 541-88-2207", "from": ""}]}}}
        activity = [{"at": 1794298512, "actor": "tpomfrey", "action": "journal", "detail": {"kind": "symptom"},
                     "ip": "203.0.113.77"},
                    {"at": 1794298600, "actor": "philippa", "action": "view", "detail": {}, "ip": "2001:db8::8a2e:370:7334"}]
        self.src = os.path.join(self.work, "sanguity-pomfrey-20261128.zip")
        with zipfile.ZipFile(self.src, "w") as z:
            z.writestr("data.json", json.dumps(data, separators=(",", ":")))
            z.writestr("settings.json", json.dumps({"_format": "sanguity-settings/2", "emergency": {"card": card}},
                                                   indent=1))
            z.writestr("activity.json", json.dumps(activity, indent=1))
            z.writestr("README.txt", "Sanguity export: Thaddeus\nExported 2026-11-28 09:30 by tpomfrey.\n")
            z.write(os.path.join(src, "documents", "3", "report.pdf"), "documents/3/report.pdf")
        # what else a log or a list of its own might hold: an address in a note kept, an outside one in a field
        self.extra = {"seen": [{"ip": "198.51.100.23", "who": "tpomfrey", "note": "from 203.0.113.77"}]}

    def test_the_copy_keeps_no_accounts_addresses_or_real_times(self):
        dst = os.path.join(self.work, "out.zip")
        rep = run(self.src, dst)
        with zipfile.ZipFile(dst) as z:
            names = z.namelist()
            text = "\n".join(z.read(n).decode("utf-8", "replace") for n in names)
            data = json.loads(z.read("data.json"))
        self.assertNotIn("activity.json", names, "the activity log is left out")
        self.assertTrue(any(rel == "activity.json" and "activity log" in why for rel, why in rep["left_out"]))
        for s in self.SECRETS:
            self.assertNotIn(s, text, f"{s!r} is still in the copy")
        j = data["journal"][0]
        off = rep["offset_days"]
        self.assertEqual(j["t"], f"{date(2026, 11, 10) + timedelta(days=off)}T08:15")
        self.assertEqual(j["at"] - 1794298512, off * 86400, "at moves with t: their difference isn't the shift")
        self.assertEqual(j["by"], data["insurance"][0]["by"], "the same account, the same made-up name")
        self.assertNotIn("settings.json", rep["unknown_format"])
        files = {n: os.path.join(self.work, "x", n) for n in names}
        with zipfile.ZipFile(dst) as z:
            z.extractall(os.path.join(self.work, "x"))
        self.assertEqual(reg.match(files)["importer"].NAME, "sanguity")
        out = reg.run(files, name="sanguity")
        self.assertEqual(len(out["data"]["journal"]), 1)
        self.assertEqual(len(out["data"]["insurance"]), 2)
        self.assertEqual(data["familyEntries"][0]["conditions"][0]["name"], "Breast cancer", "a condition isn't a name")
        self.assertIn("(maiden name ", data["requests"][0]["name"])

    def test_an_appeals_reference_and_note_are_cleaned(self):   # (#1673) appeals of claims: the plan's reference, the note
        with zipfile.ZipFile(self.src) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        data = json.loads(parts["data.json"])
        who = {"by": "tpomfrey", "at": 1794298512, "changed": None, "changed_by": None}
        one = {"of": "claim", "claim": "fict:CL-1", "rule": "aca", "level": "internal", "status": "sent", "care": "after", "days": None,
               "outcome": None, "denied": "2026-11-01", "filed": "2026-11-05", "decided": None, "prev": None, "amount": 260.0, **who}
        # (an ID-shaped one was cleaned before; one of words, or short, wasn't)
        data["appeals"] = [{**one, "id": 1, "ref": "AP-77120-QX", "note": "Called Hortensia about it."},
                           {**one, "id": 2, "ref": "Case 4471", "note": ""}]
        parts["data.json"] = json.dumps(data, separators=(",", ":")).encode()
        src = os.path.join(self.work, "with-appeals.zip")
        with zipfile.ZipFile(src, "w") as z:
            for n, b in parts.items():
                z.writestr(n, b)
        dst = os.path.join(self.work, "out-appeals.zip")
        run(src, dst)
        with zipfile.ZipFile(dst) as z:
            text = z.read("data.json").decode("utf-8")
        got = json.loads(text)["appeals"][0]
        for s in ("AP-77120-QX", "Hortensia", "4471"):
            self.assertNotIn(s, text, f"{s!r} is still in the copy")
        self.assertEqual((got["level"], got["rule"], got["status"]), ("internal", "aca", "sent"), "what the dates come from stays")
        self.assertTrue(got["ref"], "a reference still, made up")

    def test_a_disputes_bill_id_is_kept(self):   # (claim appeals 3, #1673) a dispute names its bill by the export's id
        with zipfile.ZipFile(self.src) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        data = json.loads(parts["data.json"])
        who = {"by": "tpomfrey", "at": 1794298512, "changed": None, "changed_by": None}
        data["costBills"] = [{"id": 4, "service": "2026-11-01", "provider": "Lakeside Clinic", "amount": 85.0, **who}]
        data["appeals"] = [{"id": 1, "of": "bill", "bill": 4, "rule": "none", "level": "provider", "status": "sent", "care": None,
                            "days": None, "outcome": None, "denied": "2026-11-01", "filed": "2026-11-05", "decided": None, "prev": None,
                            "amount": 85.0, "ref": "PR-77120-QX", "note": None, **who}]
        parts["data.json"] = json.dumps(data, separators=(",", ":")).encode()
        src = os.path.join(self.work, "with-dispute.zip")
        with zipfile.ZipFile(src, "w") as z:
            for n, b in parts.items():
                z.writestr(n, b)
        dst = os.path.join(self.work, "out-dispute.zip")
        run(src, dst)
        with zipfile.ZipFile(dst) as z:
            got = json.loads(z.read("data.json").decode("utf-8"))
        self.assertEqual(got["appeals"][0]["bill"], 4, "the bill it names: the same id")
        self.assertEqual(got["costBills"][0]["id"], 4)
        self.assertNotEqual(got["appeals"][0]["ref"], "PR-77120-QX")

    def test_notes_with_no_latin_letter_are_cleaned(self):
        """A note of numbers alone or in another script is replaced, or with --keep-notes cleaned, never kept."""
        src = os.path.join(self.work, "own")
        os.makedirs(src)
        with open(os.path.join(src, "numbers.txt"), "w", encoding="utf-8") as f:
            f.write("503-555-0142\n00918273\n6/23/1978\n541-88-2207\n2026-11-28 09:30\n")
        with open(os.path.join(src, "journal.json"), "w", encoding="utf-8") as f:
            json.dump({"journal": [{"t": "2026-11-11T08:15", "note": "Иван отвёз меня в клинику 28.11.2026"},
                                   {"t": "2026-11-12T08:15", "note": "503-555-0142"}]}, f, ensure_ascii=False)
        for notes in ("replace", "scrub"):
            dst = os.path.join(self.work, "out-" + notes)
            run(src, dst, notes=notes)
            text = "\n".join(t for _, t in texts(dst))
            for v in ("503-555-0142", "00918273", "6/23/1978", "541-88-2207", "2026-11-28", "28.11.2026"):
                self.assertNotIn(v, text, f"{v!r} is still in the copy ({notes})")

    def test_addresses_and_accounts_anywhere(self):
        an = A.Anonymiser(seed=SEED)
        an.json_doc(self.extra)
        an.json_doc({"by": "tpomfrey"})
        an.finish_collecting()
        out = json.dumps(an.json_doc(self.extra))
        for s in ("198.51.100.23", "203.0.113.77", "tpomfrey"):
            self.assertNotIn(s, out)
        self.assertNotIn("203.0.113.77", an.text("signed in from 203.0.113.77."))
        self.assertEqual(an.ip("127.0.0.1"), "127.0.0.1")
        self.assertEqual(an.ip("203.0.113.77, 10.1.2.3"), ", ".join(an.ip(x) for x in ("203.0.113.77", "10.1.2.3")))
        an = A.Anonymiser(seed=SEED)   # an account named for a month, before a number
        an.json_doc({"journal": [{"by": "june"}, {"by": "tpomfrey"}]})
        an.finish_collecting()
        said = an.text("dose logged by june 5 mg, tpomfrey agreed")
        self.assertNotIn("june", said)
        self.assertIn(" 5 mg, ", said)
        an = A.Anonymiser(seed=SEED)   # and after one, and a code of a month and a year
        an.json_doc({"journal": [{"by": "june"}, {"by": "april"}, {"by": "april-1990"}], "claimNumber": "SEP-2026-0042",
                     "seen": "2026-11-28"})
        an.finish_collecting()
        for t in ("dose 5 june agreed", "note 12 april said ok", "seen 3-june", "see 3/june and 2.april", "by april-1990"):
            said = an.text(t)
            self.assertNotIn("june", said)
            self.assertNotIn("april", said)
            self.assertNotIn("may-", said)
        self.assertIn(" 5 ", an.text("dose 5 june agreed"))
        self.assertEqual(an.text("ref SEP-2026-0042 paid"), f"ref {an.ident('SEP-2026-0042')} paid")
        for t, serial in (("DEC-2025-00917", "00917"), ("MAY-2026-123456", "123456"), ("28 Nov-0042", "0042")):
            self.assertNotIn(serial, an.text(t), t)
        self.assertTrue(A.Run._known_json([{"resourceType": "Patient"}]))
        self.assertFalse(A.Run._known_json([{"at": 1, "who": "x"}]), "any list isn't a format it knows")


class OwnParts(unittest.TestCase):
    """What version 0.4.0 adds to an export (visit prep, follow-ups, the documents' catalogue, tags and rules) and every
    other part Sanguity writes has a rule in the anonymiser; a field it has no rule for loses its words and is named."""

    ZQ = "Zq"   # every made-up word in these tests starts with it, so a search finds what is left

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.mkdtemp(prefix="anonymise-test-")
        cls.demo = os.path.join(cls.work, "demo")
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), cls.demo, "--unit-question"],
                       check=True, capture_output=True, timeout=300)
        with open(os.path.join(cls.demo, "data.json"), encoding="utf-8") as f:
            cls.data = json.load(f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, True)

    def zip_of(self, data, name="x.zip", settings=None, extra=()):
        path = os.path.join(self.work, name)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("README.txt", "Sanguity export: Robin Ellis\n")
            z.writestr("data.json", json.dumps(data))
            z.writestr("settings.json", json.dumps(settings or {"_format": "sanguity-settings/2"}))
            for n, body in extra:
                z.writestr(n, body)
        return path

    def anonymised(self, src, **kw):
        dst = src[:-4] + "-out.zip"
        if os.path.exists(dst):
            os.remove(dst)
        rep = run(src, dst, **kw)
        with zipfile.ZipFile(dst) as z:
            return rep, {n: z.read(n) for n in z.namelist()}

    def test_the_words_visit_prep_follow_ups_and_the_catalogue_add_are_not_kept(self):
        who = {"by": "robin.ellis", "at": 1766400000, "changed": None, "changed_by": None}
        item = lambda i, text, answer="": {"id": i, "kind": "question", "text": text, "ref": None, "state": "asked",   # noqa: E731
                                           "answer": answer, "followup": None, "carried_from": None, **who}
        data = {"events": [], "details": {}, "labs": [], "costs": [],
                "prep": [{"appt": None, "items": [item(1, "My sister Zqanna had a lump at 41", "Ask Zqmarta, ext 4417")]}],
                "docCatalog": [{"key": "documents:a2e6f20e0599255e83f46e941d3d62b2", "kind": "key", "keyKind": "dnr",
                                "filed": True, "from": "Zqrowan Zqellis", "note": "ask Zqanna",
                                "kept": "blue folder at Zqanna's, 14 Zqmarsh Lane", "tags": ["Zqanna's lump", "Zqinsurance 2026"]}],
                "docTags": [{"name": "Zqanna's lump", "colour": 3}, {"name": "Zqinsurance 2026", "colour": 1}],
                "docRules": [{"match": "any", "field": "either", "words": "Zqkowalski Zqharwick", "tags": ["Zqanna's lump"],
                              "kind": "letter", "from": "Zqmarta Zqkowalski", "on": True}],
                "followups": [{"id": 1, "text": "Tell Zqmarta about the test", "done": False, "due": "2026-12-29",
                               "show_for": [{"id": 1, "name": "robin.ellis"}], **who}]}
        own = [{"appt_ident": None, "items": [item(2, "Don't mention the drinking in front of Zqtomasz")]}]
        src = self.zip_of(data, extra=[("prep/only-me.json", json.dumps(own))])
        rep, out = self.anonymised(src)
        text = "\n".join(b.decode("utf-8", "replace") for b in out.values())
        self.assertNotIn(self.ZQ.lower(), text.lower(), "a typed word is still in the copy")
        self.assertNotIn("robin.ellis", text)
        self.assertNotIn("prep/only-me.json", out, "one person's own questions and notes aren't in a shared copy")
        self.assertTrue(any(rel == "prep/only-me.json" for rel, _ in rep["left_out"]))
        got = json.loads(out["data.json"])
        item = got["prep"][0]["items"][0]
        self.assertEqual((item["kind"], item["state"]), ("question", "asked"), "what the item is stays")
        self.assertEqual(got["followups"][0]["show_for"][0]["name"], got["followups"][0]["by"], "an account is one name")
        cat, rule = got["docCatalog"][0], got["docRules"][0]
        self.assertEqual([t["name"] for t in got["docTags"]][0], cat["tags"][0], "a tag is named the same on a document")
        self.assertEqual(cat["tags"][0], rule["tags"][0], "and in a rule")
        self.assertEqual(cat["tags"][1], got["docTags"][1]["name"])
        self.assertNotEqual(cat["tags"][0], cat["tags"][1], "two tags stay two")
        self.assertEqual(rule["from"].split()[-1], rule["words"].split()[0], "the same word, the same made-up word")
        self.assertEqual(got["docTags"][0]["colour"], 3)

    def test_a_tag_or_a_word_is_replaced_the_same_way_wherever_it_is(self):
        an = A.Anonymiser(seed=SEED)
        an.finish_collecting()
        a, b = an.label("Ana's cancer 2026"), an.label("CANCER, ana")
        self.assertNotIn("cancer", a.lower())
        self.assertNotIn("Ana", a)
        self.assertEqual(a.split()[1].lower(), b.split(",")[0].lower())
        self.assertTrue(a.split()[0].endswith("'s"), "the possessive stays")
        self.assertEqual(an.label("cancer"), an.label("cancer"))
        self.assertNotEqual(an.label("cancer"), an.label("lupus"))

    def covered(self, spec, x, where):
        """The fields of x that spec has no rule for."""
        if isinstance(spec, str):
            return []
        if isinstance(spec, tuple) and spec[0] in ("map", "each"):
            sub = [x[k] for k in x] if isinstance(x, dict) else (x if isinstance(x, list) else [])
            return [m for v in sub for m in self.covered(spec[1], v, where)]
        if isinstance(spec, tuple):
            return [m for s, v in zip(spec, x) for m in self.covered(s, v, where)] if isinstance(x, list) else []
        if isinstance(x, list):
            return [m for v in x for m in self.covered(spec, v, where)]
        if not isinstance(x, dict):
            return []
        out = []
        for k, v in x.items():
            out += self.covered(spec[k], v, f"{where}.{k}") if k in spec else [f"{where}.{k}"]
        return out

    def test_every_field_of_the_demos_export_has_a_rule(self):
        """The demo has every part of an export a person writes (demo/generate.py)."""
        missing = [m for k, spec in A.OWN.items() for m in self.covered(spec, self.data.get(k), k)]
        self.assertEqual(missing, [], "fields of the export with no rule in anonymise.OWN")
        self.assertTrue(all(self.data.get(k) for k in ("journal", "prep", "followups", "docCatalog", "docTags", "docRules")),
                        "the demo no longer fills a part: add it, or this test says nothing of it")

    def test_every_part_and_field_the_export_names_has_a_rule(self):
        """A section or a field server/export.py and its parts' checkers know of, and the anonymiser doesn't."""
        from server import export, medications, appeals, family, insurance, doccat, costplan, visitprep
        parts = set(export._checked_parts({}))
        self.assertTrue({"journal", "prep", "followups", "docCatalog", "docRules"} <= parts)
        corrections = {"edits", "same", "marks", "labmaps", "refiled", "look", "columns", "units"}
        self.assertEqual(sorted(p for p in parts - corrections - {"prepLeft"} if p not in A.OWN), [],
                         "a part the export carries that anonymise.OWN has no rule for")
        self.assertEqual(sorted(corrections - set(A.OWN["corrections"])), [])
        with open(os.path.join(ROOT, "server", "export.py"), encoding="utf-8") as f:
            src = f.read()
        plan = src[src.index("# (visit-prep 8) every prep with its shared items"):src.index("    from . import jobs")]
        named = set(re.findall(r'\(\s*"(\w+)",', plan)) | set(re.findall(r'data\["(\w+)"\]\s*=', plan))
        named |= set(re.findall(r'\("(\w+)", \w+\)', plan))
        self.assertEqual(sorted(n for n in named if n not in A.OWN and n not in ("events", "details", "labs", "costs")), [],
                         "something plan() puts in data.json that anonymise.OWN has no rule for")
        for section, names in (("medEntries", medications.FIELDS), ("appeals", appeals.FIELDS),
                               ("familyEntries", family.OWN_FIELDS), ("insurance", insurance.FIELDS),
                               ("docCatalog", doccat.FIELDS), ("costPlans", costplan.PLAN_FIELDS),
                               ("prep", ("by", "at", "changed", "changed_by")),
                               ("costBills", ("service", "provider", "amount", "due", "claim", "file"))):
            self.assertEqual([n for n in names if n not in A.OWN[section]], [], f"{section}: fields with no rule")
        self.assertEqual([n for n in visitprep.EXPORT_ITEM if n not in A.OWN["prep"]["items"]], [])

    def test_every_profile_setting_and_every_file_has_a_rule(self):
        from server import settings, export
        want = {k for k, s in settings.SETTINGS.items() if s.scope == "profile"}
        self.assertEqual(sorted(want - set(A.SETTINGS_RULES)), [], "a profile setting with no rule in anonymise.SETTINGS_RULES")
        alternatives = re.match(r"\^\((.*)\)\$", export.ALLOWED.pattern).group(1)
        files = {a.split("[")[0].split("/")[0].replace("\\", "") for a in re.split(r"\|(?![^(]*\))", alternatives)}
        self.assertEqual(sorted(f for f in files if not any(r.split("/")[0].rstrip("*") == f.rstrip("*")
                                                           or r.split("/")[0] == f for r in A.FILE_RULES)), [],
                         "a file the export writes with no entry in anonymise.FILE_RULES")

    def canaries(self, spec, x, path, out, hold):
        """x with a made-up word in every string whose rule replaces words, found again in out[word] = where."""
        if isinstance(spec, str):
            if isinstance(x, list):
                return [self.canaries(spec, v, path, out, hold) for v in x]
            if isinstance(x, str) and x.strip() and spec in ("note", "label", "person", "org", "either", "account", "phone", "id"):
                word = self.ZQ + "".join(chr(97 + int(c)) for c in str(len(out) + 1000))
                out[word] = path
                return word if spec != "phone" else "503-555-" + f"{len(out):04d}"
            return x
        if isinstance(spec, tuple) and spec[0] in ("map", "each"):
            if isinstance(x, dict):
                return {k: self.canaries(spec[1], v, path + "." + k, out, hold) for k, v in x.items()}
            return [self.canaries(spec[1], v, path + "[]", out, hold) for v in x] if isinstance(x, list) else x
        if isinstance(spec, tuple):
            return [self.canaries(s, v, path + "[]", out, hold) for s, v in zip(spec, x)] if isinstance(x, list) else x
        if isinstance(x, list):
            return [self.canaries(spec, v, path + "[]", out, hold) for v in x]
        if isinstance(x, dict):
            return {k: self.canaries(spec[k], v, path + "." + k, out, hold) if k in spec else v for k, v in x.items()}
        return x

    def test_a_canary_in_every_field_that_replaces_its_words_is_gone(self):
        found = {}
        data = json.loads(json.dumps(self.data))
        for k, spec in A.OWN.items():
            if k in data:
                data[k] = self.canaries(spec, data[k], k, found, None)
        self.assertGreater(len(found), 40, "the demo has too few typed fields for this to say much")
        rep, out = self.anonymised(self.zip_of(data, "canary.zip"))
        text = out["data.json"].decode("utf-8").lower()
        self.assertEqual({w: p for w, p in found.items() if w.lower() in text}, {}, "typed words kept")
        self.assertEqual(rep["no_rule"], [], "the demo's fields all have a rule")

    def test_a_field_with_no_rule_loses_its_words_and_is_named(self):
        data = json.loads(json.dumps(self.data))
        data["followups"][0]["nextStep"] = "Call Zqmarta at the Zqharwick desk"
        data["followups"][0]["extra"] = {"who": "Zqtomasz", "n": 4}
        data["prep"][0]["items"][0]["mood"] = ["Zqsad"]
        rep, out = self.anonymised(self.zip_of(data, "norule.zip", settings={"_format": "sanguity-settings/2",
                                                                              "newSetting": "Zqsecret words"}))
        text = (out["data.json"] + out["settings.json"]).decode("utf-8").lower()
        self.assertNotIn("zq", text)
        got = json.loads(out["data.json"])
        self.assertEqual(list(got["followups"][0]["extra"].values()), [A.REMOVED, 4], "a number stays")
        self.assertEqual(got["followups"][0]["nextStep"], A.REMOVED)
        said = " ".join(rep["no_rule"])
        for where in ("followups[].nextStep", "followups[].extra", "prep[].items[].mood", "newSetting"):
            self.assertIn(where, said)
        self.assertIn("have no rule", rep["_report"].text("out.zip"))

    def test_the_settings_a_person_typed_are_replaced(self):
        settings = {"_format": "sanguity-settings/2", "labNicknames": {"Hemoglobin": "Zqmy iron"},
                    "visitWorkouts": [{"match": "^zqphysio\\b", "name": "Zqphysio", "minutes": 45},
                                      {"match": "(?i)^zqrehab\\s+zqclass\\d+\\u00e9$", "name": "Zqrehab", "minutes": 30},
                                      {"match": "zqphysio [0-9]{1,2}$", "name": "Zqphysio", "minutes": 45},
                                      {"match": "Physio [Zqlindqvist, Zqmaren PT] {4471902}", "regex": False, "name": "Zqphysio", "minutes": 45},
                                      {"match": "zqphysio [Zqlindqvist]", "regex": True, "name": "Zqphysio", "minutes": 45}],
                    "milestones": [{"date": "2026-03-01", "label": "Zqsurgery", "primary": True}],
                    "trends.views".split(".")[0]: {"views": [{"name": "Zqmy view", "labs": ["Hemoglobin"], "default": False}]},
                    "journal": {"groups": [{"name": "Zqchemo days", "symptoms": ["Nausea"]}]},
                    "keyDocs": {"documents:a2e6f20e0599255e83f46e941d3d62b2": {"kind": "dnr", "kept": "Zqhall desk"}},
                    "costs": {"paymentChoices": {"ofx": {"care": ["Zqdr lin"], "words": ["zqlin"]}}, "taxStart": 4},
                    "sources": {"Epic": "Zqmy hospital"}}
        rep, out = self.anonymised(self.zip_of({"events": [], "details": {}}, "settings.zip", settings=settings))
        text = out["settings.json"].decode("utf-8")
        self.assertNotIn("zq", text.lower())
        got = json.loads(text)
        self.assertEqual(got["milestones"][0]["primary"], True)
        self.assertEqual(got["costs"]["taxStart"], 4)
        self.assertEqual(got["labNicknames"].keys(), {"Hemoglobin"}, "a lab's name is a vocabulary word")
        self.assertEqual(got["trends"]["views"][0]["labs"], ["Hemoglobin"])
        self.assertEqual(got["visitWorkouts"][0]["minutes"], 45)
        match = got["visitWorkouts"][0]["match"]
        self.assertRegex(match, r"^\^[a-z]+\\b$", "the pattern's anchor and its \\b stay")
        re.compile(match)
        other = got["visitWorkouts"][1]["match"]
        self.assertRegex(other, r"^\(\?i\)\^[a-z]+\\s\+[a-z]+\d*\\d\+\\u00e9\$$", "flags, escapes and the rest of the pattern stay")
        re.compile(other)
        self.assertRegex(got["visitWorkouts"][2]["match"], r"^[a-z]+ \[0-9\]\{1,2\}\$$", "a set and a count stay")
        self.assertNotIn("4471902", text, "digits in a plain rule's brackets are words like any")
        self.assertEqual(rep["no_rule"], [])
        self.assertEqual(got["_format"], "sanguity-settings/2")

    def test_the_units_an_export_was_made_with_are_kept(self):
        units = {"lab": "si", "weight": "lb", "temperature": "F", "height": "ftin"}
        rep, out = self.anonymised(self.zip_of({"events": [], "details": {}}, "units.zip", settings={
            "_format": "sanguity-settings/3", "_display": {"units": {**units, "shoe": "Zqbig"}, "note": "Zqsecret words"}}))
        got = json.loads(out["settings.json"])["_display"]
        self.assertEqual(got, {"units": {**units, "shoe": A.REMOVED}, "note": A.REMOVED})
        said = " ".join(rep["no_rule"])
        for where in ("_display.units.shoe", "_display.note"):
            self.assertIn(where, said)

    def test_the_guide_names_every_rule(self):
        with open(os.path.join(ROOT, "docs", "anonymising-exports.md"), encoding="utf-8") as f:
            guide = f.read()
        for rel in A.FILE_RULES:
            self.assertIn(rel, guide, f"the guide doesn't say what becomes of {rel}")
        for word in ("`keep`", "`label`", "`note`", "`term`", "`either`"):
            self.assertIn(word, guide)


class Refusals(unittest.TestCase):
    """Formats it can't clean and unsafe input are refused, and nothing is written."""

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="anonymise-test-")
        self.addCleanup(shutil.rmtree, self.work, True)

    def refused(self, src, words):
        dst = os.path.join(self.work, "out")
        with self.assertRaises(A.Refused) as cm:
            A.anonymise(src, dst, seed=SEED)
        self.assertIn(words, str(cm.exception))
        self.assertFalse(os.path.exists(dst))
        self.assertEqual([n for n in os.listdir(self.work) if n.startswith(".anonymise-")], [])
        return str(cm.exception)

    def zip_with(self, members, name="bad.zip"):
        p = os.path.join(self.work, name)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for info, data in members:
                z.writestr(info, data)
        return p

    def test_pdf(self):
        self.refused(os.path.join(FIX, "pdf-labs", "quest"), "can't clean PDFs")

    def test_spreadsheet(self):
        p = os.path.join(self.work, "claims.xlsx")
        with open(p, "wb") as f:
            f.write(b"PK\x03\x04 not really")
        self.refused(p, "Save a spreadsheet as CSV")

    def test_path_out_of_the_folder(self):
        self.refused(self.zip_with([("../evil.json", "{}")]), "goes up a folder")
        self.refused(self.zip_with([("/etc/evil.json", "{}")], "abs.zip"), "absolute path")

    def test_symlink(self):
        info = zipfile.ZipInfo("link.json")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.refused(self.zip_with([(info, "/etc/passwd")]), "symbolic link")

    def test_password_protected(self):
        p = self.zip_with([("a.json", "{}")])
        with open(p, "rb") as f:
            raw = bytearray(f.read())
        for sig in (b"PK\x03\x04", b"PK\x01\x02"):   # set the "encrypted" flag in both headers
            i = raw.find(sig)
            off = i + (6 if sig == b"PK\x03\x04" else 8)
            raw[off] |= 1
        with open(p, "wb") as f:
            f.write(raw)
        self.refused(p, "password-protected")

    def test_zip_bomb(self):
        self.refused(self.zip_with([("big.csv", "0," * (3 * 2 ** 20))]), "zip bomb")

    def test_zips_too_deep(self):
        inner = b'{"resourceType": "Patient"}'
        for i in range(4):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(f"level{i}.zip" if i else "p.json", inner)
            inner = buf.getvalue()
        p = os.path.join(self.work, "deep.zip")
        with open(p, "wb") as f:
            f.write(inner)
        self.refused(p, "zips inside zips")

    def test_xml_entities(self):
        src = os.path.join(ROOT, "tests", "fixtures", "ccda", "billion-laughs.xml")
        self.refused(src, "Nothing could be written")
        folder = os.path.join(self.work, "export")
        os.makedirs(folder)
        shutil.copy(src, folder)
        shutil.copy(os.path.join(ROOT, "tests", "fixtures", "ccda", "external-entity.xml"), folder)
        shutil.copy(os.path.join(FIX, "csv", "us_comma", "us_comma.csv"), folder)
        rep = A.anonymise(folder, os.path.join(self.work, "copy"), seed=SEED)
        self.assertEqual(sorted(r for r, _ in rep["left_out"]), ["billion-laughs.xml", "external-entity.xml"])
        self.assertTrue(all("entities" in why for _, why in rep["left_out"]))
        self.assertEqual(sorted(os.listdir(os.path.join(self.work, "copy"))), ["us_comma.csv"])

    def test_hostile_files_left_out(self):
        """A JSON nested past what Python can read and a binary blob are left out, said so, and the rest copied."""
        folder = os.path.join(self.work, "Robin Example export")
        os.makedirs(folder)
        with open(os.path.join(folder, "deep.json"), "w") as f:
            f.write("[" * 200000 + "]" * 200000)
        with open(os.path.join(folder, "blob.bin"), "wb") as f:
            f.write(b"\0\1\2" * 100)
        with open(os.path.join(folder, "patient.json"), "w") as f:
            json.dump({"patient": {"firstName": "Robin", "lastName": "Example", "mrn": "MRN-448812"}}, f)
        rep = A.anonymise(folder, None, seed=SEED)
        self.assertEqual(sorted(r for r, _ in rep["left_out"]), ["blob.bin", "deep.json"])
        self.assertNotIn("Robin", rep["output"])
        text = rep["_report"].text(rep["output"])
        self.assertNotIn("Robin", text, "the report names files by their new names")
        with open(os.path.join(rep["output"], "patient.json")) as f:
            p = json.load(f)["patient"]
        self.assertNotIn(p["firstName"], ("Robin", ""))
        self.assertRegex(p["mrn"], r"^MRN-\d{6}$")
        self.assertNotEqual(p["mrn"], "MRN-448812")

    def test_output_not_over_anything(self):
        src = os.path.join(FIX, "csv", "us_comma")
        os.makedirs(os.path.join(self.work, "out"))
        with self.assertRaises(A.Refused):
            A.anonymise(src, os.path.join(self.work, "out"))
        folder = os.path.join(self.work, "export")
        shutil.copytree(src, folder)
        with self.assertRaises(A.Refused):
            A.anonymise(folder, os.path.join(folder, "copy"))

    def test_command_line(self):
        r = subprocess.run([sys.executable, "-I", TOOL, os.path.join(FIX, "pdf-labs", "quest")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("refused", r.stderr)
        dst = os.path.join(self.work, "copy")
        r = subprocess.run([sys.executable, "-I", TOOL, os.path.join(FIX, "ccda", "riverbend-visit"), "-o", dst,
                            "--seed", "x", "--jitter", "5"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Anonymised copy written to", r.stdout)
        self.assertIn("Automated cleaning misses things", r.stdout)
        self.assertTrue(os.listdir(dst))


class Pieces(unittest.TestCase):
    def setUp(self):
        self.an = A.Anonymiser(seed=SEED)
        self.off = self.an.offset

    def done(self, *texts):
        """Pass 1 over the texts, then pass 2: their cleaned versions."""
        for t in texts:
            self.an.text(t)
        self.an.finish_collecting()
        return [self.an.text(t) for t in texts]

    def moved(self, y, m, d):
        return date(y, m, d) + self.off

    def test_date_spellings(self):
        self.an.finish_collecting()
        n = self.moved(2026, 3, 2)
        cases = {
            "2026-03-02": f"{n:%Y-%m-%d}", "2026-03-02T08:30:00-06:00": f"{n:%Y-%m-%d}T08:30:00-06:00",
            "20260302083000-0500": f"{n:%Y%m%d}083000-0500", "03/02/2026": f"{n:%m/%d/%Y}",
            "3/2/26": f"{n.month}/{n.day}/{n:%y}", "02.03.2026": f"{n:%d.%m.%Y}", "Mar 02, 2026": f"{n:%b %d, %Y}",
            "March 2, 2026": f"{n:%B} {n.day}, {n:%Y}", "2 March 2026": f"{n.day} {n:%B %Y}",
            "02-Mar-2026": f"{n:%d-%b-%Y}", "MAR 02, 2026 7:40 AM": f"{n:%b %d, %Y}".upper() + " 7:40 AM",
            "2024-03-09 10:00:00 -0500": f"{self.moved(2024, 3, 9):%Y-%m-%d} 10:00:00 -0500",
        }
        for orig, want in cases.items():
            self.assertEqual(self.an.date_value(orig), want, orig)
        self.assertEqual(self.an.hl7("2010"), str((date(2010, 7, 1) + self.off).year))
        self.assertEqual(self.an.date_value("04/31/2025"), "04/31/2025")   # not a real date: kept, and reported
        self.assertEqual(self.an.date_value("13.1"), None)
        self.assertEqual(self.an.date_value("135 - 145"), None)
        self.assertEqual(self.off.days % 7, 0)
        self.assertEqual(date(2026, 3, 2).weekday(), n.weekday())

    def test_day_first_when_the_export_says_so(self):
        for t in ("31/01/2025", "05/02/2025"):
            self.an.text(t)
        self.an.finish_collecting()
        n = self.moved(2025, 2, 5)
        self.assertEqual(self.an.text("05/02/2025"), f"{n:%d/%m/%Y}")
        an = A.Anonymiser(seed=SEED)   # a birth date read before the export's order is known
        doc = {"dob": "06/07/1981", "seen": ["23/11/2026", "24/11/2026", "25/11/2026"]}
        an.json_doc(doc)
        an.finish_collecting()
        y = (date(1981, 7, 6) + an.offset).year
        self.assertEqual(an.json_doc(doc)["dob"], f"01/01/{y}", "kept to the year in a day-first export too")

    def test_free_text(self):
        note = ("Dr. Jane Smith (Lakeside Clinic) called Pat Smith, RN on 555-123-4567 about MRN 00123456 and "
                "SSN 123-45-6789; reply to jane.smith@example.com. Member ID: XK4471920. Seen March 3, 2026.")
        out, again = self.done(note, "Smith said hello")
        for s in ("Jane", "Smith", "Lakeside", "555-123-4567", "00123456", "123-45-6789", "jane.smith",
                  "XK4471920", "March 3, 2026", "Pat"):
            self.assertNotIn(s, out)
        for s in ("Dr. ", "Clinic", ", RN on ", "MRN ", "SSN ", "Member ID: ", "@example.org"):
            self.assertIn(s, out)
        self.assertNotIn("Smith", again, "a surname found once is replaced everywhere")
        self.assertEqual(out, self.an.text(note), "the same text gives the same result")
        self.assertNotIn("john@", self.an.text("11/28/2026-john@example.com"), "an address straight after a date")

    def test_identifiers(self):
        self.an.finish_collecting()

        def shape(s):
            return re.sub(r"[A-Za-z]", "a", re.sub(r"\d", "0", s))
        for orig in ("PX-26-0001", "BC2026041100071", "MRN000123", "FICTIONAL-MBI-0001"):
            fake = self.an.ident(orig)
            self.assertNotEqual(fake, orig)
            self.assertEqual(shape(fake), shape(orig), "the same shape")
            self.assertEqual(self.an.ident(orig), fake, "the same everywhere")
        uuid = self.an.ident("3f2a9c1e-77b0-4c1d-9e2f-0a1b2c3d4e5f")
        self.assertRegex(uuid, r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        self.assertNotEqual(uuid, "3f2a9c1e-77b0-4c1d-9e2f-0a1b2c3d4e5f")
        self.assertTrue(self.an.ident("PX-26-0001").startswith("PX-"), "a short prefix says what kind it is")
        self.assertEqual(self.an.ident("e1"), "e1", "short keys are kept")
        npi = self.an.ident("1234567893", kind="npi")
        digits = [int(c) for c in "80840" + npi]
        total = sum(d if i % 2 == 0 else (d * 2 - 9 if d * 2 > 9 else d * 2) for i, d in enumerate(reversed(digits)))
        self.assertEqual(total % 10, 0, "a made-up NPI still has a valid check digit")

    def test_a_date_inside_a_code_moves_with_its_twins(self):
        texts_ = ("Attached lab-2026-11-28T09:30:00Z, report-2026-11-28a and export-2026-11-28T09-30-12",
                  "Visit summary 2026-11-28", "labs-2026-11-28v2")
        out = self.done(*texts_)
        n = self.moved(2026, 11, 28)
        for o in out:
            self.assertNotIn("11-28", o)
        self.assertEqual(out[1], f"Visit summary {n}")
        self.assertIn(f"report-{n}a", out[0])
        self.assertIn(f"lab-{n}T09:30:00Z", out[0])

    def test_more_spellings_of_a_date_move(self):
        texts_ = ("Visit-Summary-11.28.2026.csv", "scan-2026.11.28.csv", "Export-11_28_2026.csv", "Befund-28.11.2026.csv",
                  "lab-results-11-28-2026_2.csv", "labs-20261128a.csv", "Nov-2026", "statement-Nov-2026.csv",
                  "28/Nov/2026", "28.Nov.2026", "seen 28 Nov", "28th November", "anchor 2026-11-28",
                  "EOB Nov 2026-1.pdf", "Statement Nov 2026_2.pdf", "28 Nov-2 Dec 2026")
        out = self.done(*texts_)
        n = self.moved(2026, 11, 28)
        for t, o in zip(texts_, out):
            self.assertNotEqual(t, o, "moves with the plain date beside it")
        self.assertEqual(out[1], f"scan-{n:%Y.%m.%d}.csv")
        self.assertEqual(out[2], f"Export-{n:%m_%d_%Y}.csv")
        self.assertEqual(out[0], f"Visit-Summary-{n:%m.%d.%Y}.csv")
        self.assertEqual(out[3], f"Befund-{n:%d.%m.%Y}.csv")
        self.assertEqual(out[4], f"lab-results-{n:%m-%d-%Y}_2.csv")
        self.assertEqual(out[5], f"labs-{n:%Y%m%d}a.csv")
        self.assertEqual(out[8], f"{n.day:02d}/{n:%b}/{n.year}")
        self.assertNotIn("28 Nov", out[10])
        self.assertNotIn("November", out[11])
        my = self.an.text("Nov 2026")   # a month and year moves as one
        self.assertEqual(out[13:15], [f"EOB {my}-1.pdf", f"Statement {my}_2.pdf"])
        self.assertNotIn("Dec 2026", out[15])
        for t in ("v1.2.3", "pg 12-13-14", "BP 120/80", "2 may", "28/Nov", "1-2-3-2026", "tablet 2-3-26",
                  "DISSOLVE 1 TAB X 3 MAY CAUSE HEADACHE", "TAKE 1-2 MAY REPEAT IN 2 HOURS", "Qty: 30\nMay refill",
                  "Refills: 2\nMay substitute", "VA 20/20 OCT normal", "WBC 5 DEC from prior", "seen 5 May"):
            self.assertEqual(self.an.text(t), t, "not a date")
        n5 = self.moved(2026, 5, 5)
        self.assertEqual(self.an.text("seen 5th May"), f"seen {n5.day}{'th' if 10 <= n5.day <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n5.day % 10, 'th')} {n5:%B}")
        self.assertNotEqual(self.an.date_value("28 NOV"), "28 NOV", "a whole field that is a day and month moves")

    def test_a_date_after_a_hyphen_or_with_a_month_name_between_moves(self):
        texts_ = ("My_Chart-11-28-2026.csv", "lab_results-11.28.2026.csv", "Scan (1)-11.28.2026.csv",
                  "Café-28.11.2026.pdf", "11/28/2026-12/31/2026", "Nov/28/2026", "Nov.28.2026", "2026-Nov-28",
                  "2026/Nov/28", "scan-28.Nov.2026.pdf", "anchor 2026-11-28", "DOS:11/28/2026", "11/28/26-11/28/26",
                  "Labs 28-Nov-2026.10.30.pdf")
        out = self.done(*texts_)
        n, e = self.moved(2026, 11, 28), self.moved(2026, 12, 31)
        self.assertEqual(out[:5], [f"My_Chart-{n:%m-%d-%Y}.csv", f"lab_results-{n:%m.%d.%Y}.csv",
                                   f"Scan (1)-{n:%m.%d.%Y}.csv", f"Café-{n:%d.%m.%Y}.pdf", f"{n:%m/%d/%Y}-{e:%m/%d/%Y}"])
        self.assertEqual(out[5:10], [f"{n:%b}/{n.day:02d}/{n.year}", f"{n:%b}.{n.day:02d}.{n.year}",
                                     f"{n.year}-{n:%b}-{n.day:02d}", f"{n.year}/{n:%b}/{n.day:02d}",
                                     f"scan-{n.day:02d}.{n:%b}.{n.year}.pdf"])
        self.assertEqual(out[11:14], [f"DOS:{n:%m/%d/%Y}", f"{n:%m/%d/%y}-{n:%m/%d/%y}",
                                      f"Labs {n.day:02d}-{n:%b}-{n.year}.10.30.pdf"], "after a label, a range's end, a day and month")

    def test_a_long_run_of_letters_and_digits_is_cleaned_in_linear_time(self):
        import time
        self.an.finish_collecting()
        def took(f):   # the fastest of up to three, as a busy machine may hold one of them up; quadratic work is slow in all
            best = 9e9
            for _ in range(3):
                t = time.perf_counter()
                f()
                best = min(best, time.perf_counter() - t)
                if best < 1.5:
                    break
            return best
        long = "a" + "0123456789abcdef" * 12500   # 200,000 hex characters: a waveform or a hash list in one field
        self.assertLess(took(lambda: self.an.text(long)), 1.5)
        for run_ in ("q" + "f" * 120000, "q" + "a." * 60000):   # no "@": the email rule starts only at a run's start
            self.assertLess(took(lambda: self.an.json_doc({"x": run_})), 1.5, run_[:4])
        for field in ("28 Nov / " * 100000, "1 Sept, " * 4000 + "(approx)"):   # a long field that looks like dates
            self.assertLess(took(lambda: self.an.date_value(field)), 1.5, field[:8])

    def test_a_year_is_never_an_identifier(self):
        """A year in a code (Nov-2026, INV-2026-0042) or a resource's id "2026" leaves ISO dates of that year whole."""
        an = A.Anonymiser(seed=SEED)
        docs = [{"resourceType": "Observation", "id": "2026", "effectiveDateTime": "2026-11-28",
                 "code": {"text": "Statement Nov-2026: visit of 2026-11-28, next 2026-12-05"}},
                {"resourceType": "DocumentReference", "id": "d1", "date": "2026-11-28T09:30:12Z",
                 "description": "INV-2026-0042: visit of 2026-11-28, ref-2026-A"}]
        for d in docs:
            an.json_doc(d)
        an.finish_collecting()
        out = json.dumps([an.json_doc(d) for d in docs])
        n, n2 = date(2026, 11, 28) + an.offset, date(2026, 12, 5) + an.offset
        self.assertNotIn("11-28", out)
        self.assertNotIn("12-05", out)
        self.assertEqual(out.count(str(n)), 4, out)
        self.assertIn(f"next {n2}", out)

    def test_names(self):
        an = self.an
        for s in ("Ellis, Rowan J", "DR. AVERY LIN", "Jordan Pike, RN"):
            an.person(s)
        an.finish_collecting()
        self.assertRegex(an.person("Ellis, Rowan J"), r"^[A-Z][a-z]+, [A-Z][a-z]+ [A-Z]$")
        self.assertRegex(an.person("DR. AVERY LIN"), r"^DR\. [A-Z]+ [A-Z]+$")
        self.assertTrue(an.person("Jordan Pike, RN").endswith(", RN"))
        self.assertNotIn("Ellis", an.text("Ask Rowan Ellis"))
        self.assertTrue(an.looks_like_org("MAPLE GROVE MEDICAL CENTER"))
        self.assertFalse(an.looks_like_org("Dr. Rowan Ellis"))
        self.assertTrue(an.org("Valley Reference Laboratory").endswith(" Reference Laboratory"))

    def test_ofx_sgml_what_the_fixtures_dont_hold(self):
        """(#1164) An OFX 1 file with no header (named .txt), and one whose header has a file id and a line about its
        owner, a comment, a payee in lower case and one with an entity: each is cleaned and still reads."""
        work = tempfile.mkdtemp(prefix="anonymise-ofx-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        body = ("<BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD<BANKACCTFROM><BANKID>121000358<ACCTID>98765432101"
                "<ACCTTYPE>CHECKING</BANKACCTFROM><BANKTRANLIST>"
                "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260302<TRNAMT>-25.00<FITID>A1B2C3D4<NAME>venmo jane quillfeather"
                "<MEMO>for robin</STMTTRN>"
                "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260303<TRNAMT>-30.00<FITID>A1B2C3D5<NAME>Rowan &amp; Ellis Dental"
                "</STMTTRN></BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n")
        src = os.path.join(work, "in")
        os.makedirs(src)
        with open(os.path.join(src, "download.ofx"), "w", encoding="utf-8", newline="") as f:
            f.write("OFXHEADER:100\r\nDATA:OFXSGML\r\nNEWFILEUID:4F2A9C3D11\r\nPrepared for Robin Fairweather\r\n\r\n"
                    "<OFX><!-- for robin.fairweather@example.com, shared with my sister tamsin -->" + body)
        with open(os.path.join(src, "statement.txt"), "w", encoding="utf-8") as f:
            f.write("<OFX>" + body)
        self.assertEqual([A.file_kind(n, os.path.join(src, n)) for n in ("download.ofx", "statement.txt")], ["ofx", "ofx"])
        dst = os.path.join(work, "out")
        rep = run(src, dst)
        self.assertEqual(rep["left_out"], [])
        copy = dict(texts(dst))
        for rel in ("download.ofx", "statement.txt"):
            with self.subTest(rel=rel):
                text = copy[rel]
                for s in ("4F2A9C3D11", "Robin", "Fairweather", "example.com", "tamsin", "venmo", "jane", "quillfeather",
                          "Rowan", "Ellis", "121000358", "98765432101", "A1B2C3D4", "20260302"):
                    self.assertNotIn(s.lower(), text.lower())
                self.assertIn("&amp; ", text)
                rows = P.parse({rel: os.path.join(dst, rel)}, choose={"words": ["dental"]})
                pays = rows["data"]["outOfPocket"]["payments"]
                self.assertEqual(rows["choice"]["read"], 2)
                self.assertEqual([p["amount"] for p in pays], [30.0])
                self.assertRegex(pays[0]["payee"], r"^[A-Z][a-z]+ & [A-Z][a-z]+ Dental$")
                self.assertEqual(pays[0]["d"], self.moved(2026, 3, 3).isoformat())
        self.assertTrue(copy["download.ofx"].startswith("OFXHEADER:100\r\nDATA:OFXSGML\r\nNEWFILEUID:"))
        self.assertIn("\r\nText removed.\r\n", copy["download.ofx"])

    def test_qif_what_the_fixtures_dont_hold(self):
        """(#1164, finance 5) A QIF file named .txt with an HSA card's number in its account's name, a 1900s-style
        padded date ("12/21' 7"), a check number, a person paid by Venmo with a note and a category naming them, and a
        transfer to an account named for its owner: each is cleaned, and the copy is still QIF and reads."""
        work = tempfile.mkdtemp(prefix="anonymise-qif-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        src = os.path.join(work, "in")
        os.makedirs(src)
        path = os.path.join(src, "export.txt")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write("!Account\nNHSA Card 000099990921\nTCCard\n^\n!Type:CCard\n"
                    "D12/21' 7\nT-25.00\nN4471\nPVENMO JANE QUILLFEATHER\nMfor robin\nLGifts:Jane Quillfeather\n^\n"
                    "D 1/ 2'26\nT-30.00\nPROWAN & ELLIS DENTAL\nL[Quillfeather Savings]\n^\n")
        any_text = os.path.join(src, "x.qif")
        with open(any_text, "w", encoding="utf-8") as f:
            f.write("Some notes, not QIF at all\n")
        self.assertEqual((A.file_kind("export.txt", path), A.file_kind("x.qif", any_text)), ("qif", "qif"))
        os.remove(any_text)
        dst = os.path.join(work, "out")
        rep = run(src, dst)
        self.assertEqual((rep["left_out"], rep["unknown_format"]), ([], []))
        out = os.path.join(dst, "export.txt")
        with open(out, encoding="utf-8") as f:
            copy = f.read()
        for s in ("000099990921", "4471", "jane", "quillfeather", "robin", "rowan", "ellis"):
            self.assertNotIn(s, copy.casefold())
        self.assertRegex(copy, r"(?m)^NHSA Card [0-9]{12}$")
        self.assertRegex(copy, r"(?m)^L\[[A-Z][a-z]+ Savings\]$")
        days = re.findall(r"(?m)^D(.*)$", copy)
        self.assertEqual(len(days), 2)
        for v, (y, m, d) in zip(days, ((2007, 12, 21), (2026, 1, 2))):
            with self.subTest(v=v):
                got = re.fullmatch(r"\s*([0-9]{1,2})/\s*([0-9]{1,2})'\s*([0-9]{1,4})\s*", v)
                self.assertIsNotNone(got, v)
                year = int(got[3]) + (2000 if len(got[3]) <= 2 else 0)
                self.assertEqual(date(year, int(got[1]), int(got[2])), self.moved(y, m, d))
                self.assertEqual(re.sub(r"[0-9 ]", "", v), "/'")
        self.assertEqual(Q.detect({"export.txt": out}), 0.98)
        self.assertEqual(Q.parse({"export.txt": out})["choices"]["total"], 2)

    def test_qif_account_numbers_in_short_groups_are_made_up(self):
        """(#1164, finance 5) An account's number written in groups shorter than four digits (dots, commas, spaces
        between), in its "!Account" record or a transfer's "[account]", is one number all the same: made up whole."""
        work = tempfile.mkdtemp(prefix="anonymise-qif-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        src = os.path.join(work, "in")
        os.makedirs(src)
        with open(os.path.join(src, "export.qif"), "w", encoding="utf-8", newline="") as f:
            f.write("!Account\nNGiro 12.34.56.789\nTBank\n^\n!Type:Bank\n"
                    "D3/20'26\nT-40.00\nPLAKESIDE CLINIC\nL[Acct 000,123,454,471]\n^\n"
                    "D3/21'26\nT-10.00\nPLAKESIDE CLINIC\nL[HSA 12 34 56 78 90]\n^\n")
        dst = os.path.join(work, "out")
        rep = run(src, dst)
        self.assertEqual((rep["left_out"], rep["unknown_format"]), ([], []))
        out = os.path.join(dst, "export.qif")
        with open(out, encoding="utf-8") as f:
            copy = f.read()
        for s in ("12.34.56.789", "56.789", "000,123,454,471", "454,471", "12 34 56 78 90", "78 90"):
            self.assertNotIn(s, copy)
        self.assertEqual(Q.detect({"export.qif": out}), 0.98)

    def test_ofx_payees_who_are_people_are_replaced_with_keep_organisations_too(self):
        """(#1164, review I1) A statement's payee who is a person, short or accented ("Zoë Ng", "BO LI", "JOHN Q
        SMITHERS"), is replaced as a person's name, with --keep-organisations too, in OFX 1 and 2, and so is one in a
        line with a check, transfer or confirmation number, an "&" or a POS or bank word (round 2): no part of any of
        their names is left in its NAME, and the words that say how the money moved ("POS DEBIT") are kept. A payee with a care or business word ("LAKESIDE CLINIC #42") is cleaned as an
        organisation, every word of its own however short or accented, and kept with --keep-organisations, as the
        bank's own name is."""
        people = {"Zoë Ng": ["Zoë", "Ng"], "BO LI": ["BO", "LI"], "JOHN Q SMITHERS": ["JOHN", "Q", "SMITHERS"],
                  "CHECK 1042 TO JOHN SMITH": ["JOHN", "SMITH"], "ONLINE TRANSFER TO MARY Q JONES": ["MARY", "JONES"],
                  "ZELLE TO ANNE-MARIE LI": ["ANNE", "MARIE", "LI"], "ZELLE TO 王小明 1234": ["王小明"],
                  "TOM HARDY 2": ["TOM", "HARDY"], "ZELLE PAYMENT TO BO LI CONF# 88412": ["BO", "LI"],
                  "AL & SUE WU": ["AL", "SUE", "WU"], "POS DEBIT JANE DOE": ["JANE", "DOE"],
                  "BANK TRANSFER TO KIM PARK": ["KIM", "PARK"]}
        businesses = {"LAKESIDE CLINIC #42": ["LAKESIDE"], "ÅSA ÖBERG DENTAL": ["ÅSA", "ÖBERG"],
                      "OX & YU FAMILY DENTAL": ["OX", "YU"]}
        payees = list(people) + list(businesses)

        def doc(closed):
            def leaf(t, v):
                v = v.replace("&", "&amp;")
                return f"<{t}>{v}</{t}>" if closed else f"<{t}>{v}"
            rows = "".join("<STMTTRN>" + leaf("TRNTYPE", "DEBIT") + leaf("DTPOSTED", f"202603{i + 10}")
                           + leaf("TRNAMT", f"-{i + 10}.00") + leaf("FITID", f"F{i}0000") + leaf("NAME", p) + "</STMTTRN>"
                           for i, p in enumerate(payees))
            return (('<?xml version="1.0" encoding="UTF-8"?>\n<?OFX OFXHEADER="200" VERSION="211"?>\n' if closed
                     else "OFXHEADER:100\nDATA:OFXSGML\nENCODING:UTF-8\n\n")
                    + "<OFX><SIGNONMSGSRSV1><SONRS><FI>" + leaf("ORG", "Example Bank") + "</FI></SONRS></SIGNONMSGSRSV1>"
                    + "<BANKMSGSRSV1><STMTTRNRS><STMTRS>" + leaf("CURDEF", "USD") + "<BANKACCTFROM>"
                    + leaf("BANKID", "121000358") + leaf("ACCTID", "98765432101") + leaf("ACCTTYPE", "CHECKING")
                    + "</BANKACCTFROM><BANKTRANLIST>" + rows + "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>\n")
        work = tempfile.mkdtemp(prefix="anonymise-ofx-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        src = os.path.join(work, "in")
        os.makedirs(src)
        for rel, closed in (("sgml.ofx", False), ("xml.ofx", True)):
            with open(os.path.join(src, rel), "w", encoding="utf-8") as f:
                f.write(doc(closed))
        for keep in (False, True):
            dst = os.path.join(work, f"out-{keep}")
            run(src, dst, keep_orgs=keep)
            for rel in ("sgml.ofx", "xml.ofx"):
                with open(os.path.join(dst, rel), encoding="utf-8") as f:
                    text = f.read()
                names = re.findall(r"<NAME>([^<\r\n]*)", text)
                with self.subTest(keep_orgs=keep, rel=rel):
                    gone = ["Zoë", "Ng", "BO", "LI", "JOHN", "Q", "SMITHERS"] + ([] if keep else ["LAKESIDE", "ÅSA", "ÖBERG"])
                    for word in gone:
                        self.assertIsNone(re.search(rf"(?i)(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", text),
                                          f"{word!r} is still in {rel}")
                    if keep:
                        self.assertIn("LAKESIDE CLINIC #42", text)
                        self.assertIn("ÅSA ÖBERG DENTAL", text)
                        self.assertIn("Example Bank", text)
                    else:
                        self.assertRegex(text, r"<NAME>[A-Z]+ CLINIC #42")
                        self.assertRegex(text, r"<NAME>[A-Z]+ [A-Z]+ DENTAL")
                        self.assertRegex(text, r"<NAME>[A-Z]+ &amp; [A-Z]+ FAMILY DENTAL")
                    self.assertEqual(P.parse({rel: os.path.join(dst, rel)})["choices"]["total"], len(payees))
                    self.assertEqual(len(names), len(payees))
                for p, name in zip(payees, names):
                    parts = people[p] if p in people else [] if keep else businesses[p]
                    with self.subTest(keep_orgs=keep, rel=rel, payee=p):
                        if keep and p in businesses:
                            self.assertEqual(name, p.replace("&", "&amp;"))
                        for said in ("ONLINE TRANSFER TO ", "POS DEBIT ", "BANK TRANSFER TO "):
                            if p.startswith(said):   # how the money moved: no one's name, kept (and not sought in every text)
                                self.assertTrue(name.startswith(said), name)
                        if p.startswith("CHECK 1042 TO "):   # (round 3) its words kept, its number replaced as an identifier
                            self.assertRegex(name, r"^CHECK [0-9]{4} TO ")
                            self.assertNotIn("1042", name)
                        for word in parts:
                            self.assertIsNone(re.search(rf"(?i)(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", name),
                                              f"{word!r} is still in {name!r}")

    def test_ofx_payees_named_by_a_kept_word_are_replaced(self):
        """(#1164, review round 2: R2-I1, R2-M1) A person whose name is itself a business or bank word ("RITA CROSS",
        "JO SENIOR", "MICHELLE BRANCH", "EDDIE MONEY") is replaced, with --keep-organisations too, in OFX 1 and 2: a
        bank word is kept only in the line's leading run ("CHECK 1042 TO"), a name-like word doesn't make a business,
        and in a line with a care word the words after "TO" or "*" are a person's. Every run of four digits or more is
        replaced as an identifier, the same one as elsewhere: a check number as its CHECKNUM, a ZIP code. A payee named
        with a care word alone ("ROSE CLINIC") is kept whole with --keep-organisations, as the guide says."""
        people = {"ZELLE TO RITA CROSS": ["RITA", "CROSS"], "VENMO *AMY WING": ["AMY", "WING"],
                  "ZELLE TO LUCY BLUE": ["LUCY", "BLUE"], "PAYMENT TO JO SENIOR": ["JO", "SENIOR"],
                  "ZELLE TO THE NGUYEN FAMILY": ["NGUYEN"], "CHECK 1042 TO MARY ST JOHN": ["MARY", "ST", "JOHN", "1042"],
                  "ZELLE TO MICHELLE BRANCH": ["MICHELLE", "BRANCH"], "EDDIE MONEY": ["EDDIE", "MONEY"],
                  "JOHN BANK": ["JOHN", "BANK"], "TOM ORDER": ["TOM", "ORDER"], "KIT DEPOSIT": ["KIT", "DEPOSIT"],
                  "PAYMENT TO IRIS CLINIC": ["IRIS"], "ZELLE 4111111111111111 IDA": ["ZELLE", "IDA", "4111111111111111"],
                  "CHECK ١٢٣٤٥ TO ANA LI": ["ANA", "LI", "١٢٣٤٥"],   # digits of any script
                  "WALGREENS #12345 SPRINGFIELD IL 62704": ["WALGREENS", "SPRINGFIELD", "IL", "12345", "62704"]}
        businesses = {"ROSE CLINIC": ["ROSE"], "LAKESIDE CLINIC MAPLETON UT 84664": ["LAKESIDE", "MAPLETON", "UT", "84664"]}
        payees = list(people) + list(businesses)
        work = tempfile.mkdtemp(prefix="anonymise-ofx-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        src = os.path.join(work, "in")
        os.makedirs(src)
        rows = [(p, "1042" if p.startswith("CHECK 1042") else None) for p in payees]
        for rel, closed in (("sgml.ofx", False), ("xml.ofx", True)):
            with open(os.path.join(src, rel), "w", encoding="utf-8") as f:
                f.write(ofx_payee_doc(rows, closed))
        for keep in (False, True):
            dst = os.path.join(work, f"out-{keep}")
            run(src, dst, keep_orgs=keep)
            for rel in ("sgml.ofx", "xml.ofx"):
                with open(os.path.join(dst, rel), encoding="utf-8") as f:
                    text = f.read()
                names = re.findall(r"<NAME>([^<\r\n]*)", text)
                check = re.findall(r"<CHECKNUM>([0-9]+)", text)
                with self.subTest(keep_orgs=keep, rel=rel):
                    self.assertEqual(P.parse({rel: os.path.join(dst, rel)})["choices"]["total"], len(payees))
                    self.assertEqual((len(names), len(check)), (len(payees), 1))
                    self.assertNotEqual(check[0], "1042")
                for p, name in zip(payees, names):
                    with self.subTest(keep_orgs=keep, rel=rel, payee=p):
                        if keep and p == "ROSE CLINIC":
                            self.assertEqual(name, p)
                        if keep and p.startswith("LAKESIDE"):
                            self.assertRegex(name, r"^LAKESIDE CLINIC MAPLETON UT [0-9]{5}$")
                        if p.startswith("CHECK 1042 TO "):
                            self.assertEqual(name[:len("CHECK 1042 TO ")], f"CHECK {check[0]} TO ")
                        if p.startswith("PAYMENT TO "):
                            self.assertTrue(name.startswith("PAYMENT TO "), name)
                        if "4111111111111111" in p:   # made up as a bank's number: digits for digits
                            self.assertRegex(name, r"(?<![0-9A-Za-z])[0-9]{16}(?![0-9A-Za-z])")
                        for word in people[p] if p in people else [] if keep else businesses[p]:
                            self.assertIsNone(re.search(rf"(?i)(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", name),
                                              f"{word!r} is still in {name!r}")
                            if word.isdigit():
                                self.assertNotIn(word, name)

    def test_ofx_payees_kept_as_businesses_lose_a_name_found_elsewhere(self):
        """(#1164, review round 3: R3-M1) With --keep-organisations a payee with a care word is kept, but each word of it
        that names a person elsewhere in the export (a Patient named Mary Smith) is replaced as it is there; without it
        they're replaced too. In OFX 1 and 2."""
        payees = ["MARY DENTAL", "SMITH DENTAL", "MARY SMITH DENTAL", "Mary Smith Dental", "MARY'S DENTAL",
                  "PHARMACY MARY SMITH"]
        work = tempfile.mkdtemp(prefix="anonymise-ofx-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        src = os.path.join(work, "in")
        os.makedirs(src)
        with open(os.path.join(src, "fhir.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "Patient", "name": [{"given": ["Mary"], "family": "Smith"}],
                       "birthDate": "1980-01-02"}, f)
        for rel, closed in (("sgml.ofx", False), ("xml.ofx", True)):
            with open(os.path.join(src, rel), "w", encoding="utf-8") as f:
                f.write(ofx_payee_doc([(p, None) for p in payees], closed))
        for keep in (False, True):
            dst = os.path.join(work, f"out-{keep}")
            run(src, dst, keep_orgs=keep)
            with open(os.path.join(dst, "fhir.json"), encoding="utf-8") as f:
                name = json.load(f)["name"][0]
            given, family = name["given"][0], name["family"]
            self.assertNotIn("mary", (given.casefold(), family.casefold()))
            self.assertNotIn("smith", (given.casefold(), family.casefold()))
            for rel in ("sgml.ofx", "xml.ofx"):
                with open(os.path.join(dst, rel), encoding="utf-8") as f:
                    names = re.findall(r"<NAME>([^<\r\n]*)", f.read())
                self.assertEqual(len(names), len(payees))
                for p, got in zip(payees, names):
                    with self.subTest(keep_orgs=keep, rel=rel, payee=p):
                        for word in ("Mary", "Smith"):
                            self.assertIsNone(re.search(rf"(?i)(?<![^\W\d_]){word}(?![^\W\d_])", got),
                                              f"{word!r} is still in {got!r}")
                        if keep and p.casefold().endswith(" dental"):   # a business, kept but for the name
                            self.assertTrue(got.casefold().endswith(" dental"), got)
                        if keep and p.casefold() == "mary smith dental":   # replaced as it is in the Patient
                            self.assertEqual(got.casefold(), f"{given} {family} dental".casefold())

    def test_ofx_payee_numbers_are_replaced_in_the_payee_only(self):
        """(#1164, review round 3: R3-M2) A payee's number of four digits or more is replaced there and only there: the
        same number in a claims CSV's amount or year is kept. A payee's number that is an identifier too (its check's
        CHECKNUM) is replaced as that is, so "CHECK 1042" still matches its check. Both modes, OFX 1 and 2."""
        every = "".join(chr(c) for a, b in A.OFX_MASKS for c in range(a, b))   # no character left to mask with
        rows = [("STORE 1450 MAIN", None), ("SHOP 2026", None), ("CHECK 1042 TO ANA LI", "1042"),
                ("STORE 1450 " + every, None), ("SHOP 77123", None)]
        work = tempfile.mkdtemp(prefix="anonymise-ofx-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        src = os.path.join(work, "in")
        os.makedirs(src)
        with open(os.path.join(src, "claims.csv"), "w", encoding="utf-8") as f:
            f.write("Service Date,Provider,Billed,Patient Responsibility\n2026-03-02,Lakeside Clinic,1450.00,2026\n")
        claims_json = {"serviceDate": "2026-03-02", "billed": "1450", "patientResponsibility": "77123",
                       "provider": "Lakeside Clinic"}
        with open(os.path.join(src, "z_claims.json"), "w", encoding="utf-8") as f:   # read after the statements
            json.dump({"claims": [claims_json]}, f)
        for rel, closed in (("sgml.ofx", False), ("xml.ofx", True)):
            with open(os.path.join(src, rel), "w", encoding="utf-8") as f:
                f.write(ofx_payee_doc(rows, closed))
        for keep in (False, True):
            dst = os.path.join(work, f"out-{keep}")
            run(src, dst, keep_orgs=keep)
            with open(os.path.join(dst, "claims.csv"), encoding="utf-8") as f:
                claims = f.read().splitlines()
            with self.subTest(keep_orgs=keep, rel="claims.csv"):
                self.assertTrue(claims[1].endswith(",1450.00,2026"), claims[1])
            with open(os.path.join(dst, "z_claims.json"), encoding="utf-8") as f:
                claim = json.load(f)["claims"][0]
            with self.subTest(keep_orgs=keep, rel="z_claims.json"):
                self.assertEqual((claim["billed"], claim["patientResponsibility"]), ("1450", "77123"))
            for rel in ("sgml.ofx", "xml.ofx"):
                with open(os.path.join(dst, rel), encoding="utf-8") as f:
                    text = f.read()
                names = re.findall(r"<NAME>([^<\r\n]*)", text)
                check = re.findall(r"<CHECKNUM>([0-9]+)", text)
                with self.subTest(keep_orgs=keep, rel=rel):
                    self.assertEqual((len(names), len(check)), (len(rows), 1))
                    self.assertNotEqual(check[0], "1042")
                    self.assertRegex(names[0], r"^STORE [0-9]{4} MAIN$")
                    self.assertNotIn("1450", names[0])
                    self.assertRegex(names[1], r"^[A-Z]+ [0-9]{4}$")
                    self.assertNotIn("2026", names[1])
                    self.assertEqual(names[2][:len("CHECK 1042 TO ")], f"CHECK {check[0]} TO ")
                    self.assertEqual(names[3], names[0][:-len("MAIN")] + every)
                    self.assertRegex(names[4], r"^[A-Z]+ [0-9]{5}$")
                    self.assertNotIn("77123", names[4])

    def test_ofx_sgml_made_to_backtrack_is_read_in_linear_time(self):
        """(#1164) Comments opened and never closed, and a memo with a long run of spaces inside it: each was
        quadratic (11.8 s at 40,000), and is read in one pass."""
        n = 100_000
        work = tempfile.mkdtemp(prefix="anonymise-ofx-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        for crafted in ("<OFX>" + "<!--" * n + "<NAME>x</OFX>", "<OFX><MEMO>a" + " " * n + "b</OFX>",
                        "<OFX><NAME>a" + " " * n + "b</OFX>"):
            for collecting in (True, False):
                an = A.Anonymiser(seed=SEED)
                if not collecting:
                    an.finish_collecting()
                started = time.process_time()
                A.ofx_file(an, os.path.join(work, "out.ofx"), "OFXHEADER:100\n\n" + crafted, "utf-8", b"")
                self.assertLess(time.process_time() - started, 5.0, crafted[:20])

    def test_placeholders(self):
        self.assertTrue(A._pdf().startswith(b"%PDF-1.4") and A._pdf().rstrip().endswith(b"%%EOF"))
        self.assertTrue(A._png().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(A._jpeg().startswith(b"\xff\xd8") and A._jpeg().endswith(b"\xff\xd9"))
        self.assertTrue(A.GIF.startswith(b"GIF89a") and len(A.GIF) == 43)

    def test_standard_library_only(self):
        with open(TOOL, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertEqual(mods - set(sys.stdlib_module_names), set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
