#!/usr/bin/env python3
"""Out-of-pocket costs without a finance-app export (server/oop.py, server/routes_costs.py, issue #55): where each
amount came from (typed in, a finance export, a claim's share); payments typed in with an HSA/FSA tag and a receipt
kept as a document; payments matched to claims by amount, date and provider, or by hand; the same payment arriving
two ways counted once; marks made on the Costs tab (roles, the CSRF check, the activity log, encrypted at rest);
and "oop" never stored from an import. Fictional data only.

  python3 tests/test_costs.py
"""
import json, os, re, shutil, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-costs-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, db as dbm, main, oop, pdfdoc, profiles, records, taxreport   # noqa: E402
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
_doc = pdfdoc.Document(title="A fictional receipt")   # a real one-page PDF: a file attached is checked as a document's is
_doc.page().text(50, 740, "A fictional receipt", size=12)
RECEIPT = _doc.output()
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites"}
CLINIC, IMAGING = "Lakeside Clinic (fictional)", "Harbor Imaging (fictional)"


def claim(eid, key, t, title, prov, owe):
    return ({"id": eid, "t": t + "T12:00:00", "k": "claim", "title": title, "sub": prov, "key": key},
            {"id": eid, "d": t, "ins": "Example Health (fictional)", "billed": owe * 4, "paid": owe * 3, "owe": owe,
             "status": "Paid", "kind": "medical", "cat": "Doctor visits", "prov": prov, "title": title})


CLAIMS = [claim(10, "uhc:CL-1", "2026-03-02", "Office visit", CLINIC, 60.0),
          claim(11, "uhc:CL-2", "2026-04-10", "MRI brain", IMAGING, 250.0),
          claim(12, "uhc:CL-3", "2026-05-01", "Follow-up visit", CLINIC, 40.0)]
EXPORT = [   # a finance app's export (build.py's payments.json): no keys of their own
    {"d": "2026-02-01", "payee": "Example Health (fictional)", "group": "Health insurance premiums", "amount": 300.0, "account": "Checking", "memo": "", "est": False},
    {"d": "2026-03-20", "payee": "LAKESIDE CLINIC 0423", "group": "Medical bills", "amount": 60.0, "account": "HSA Card", "memo": "Statement", "est": False},
    {"d": "2026-04-25", "payee": "Harbor Imaging", "group": "Medical bills", "amount": 100.0, "account": "Visa", "memo": "Plan payment 1", "est": False},
]
BUILT = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
         "events": [e for e, _ in CLAIMS], "details": {}, "labs": [], "costs": [c for _, c in CLAIMS],
         "upcoming": [], "problems": [], "milestones": [], "outOfPocket": {"payments": EXPORT, "exported": "2026-10-31"}}


def client():
    return TestClient(main.app, base_url="http://testserver")


class Costs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(BUILD, "data.json"), "w", encoding="utf-8") as f:
            json.dump(BUILT, f)
        cls.ctx = client().__enter__()
        db = dbm.connect()
        uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = db.execute("SELECT id FROM profiles WHERE linked_build=1").fetchone()[0]
        for who, role in (("robin", "owner"), ("kim", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (uids[who], cls.pid, role))
        db.close()
        cls.robin, cls.kim = cls.login("robin"), cls.login("kim")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def data(self):
        return whole(self.robin, self.pid)

    def oop(self):
        d = self.data()
        return d, {p["i"]: p for p in d["oop"]["payments"]}, {c["id"]: c for c in d["oop"]["claims"]}

    def claim_id(self, d, key):
        return next(e["id"] for e in d["events"] if e.get("key") == key)

    def mark(self, status=200, c=None, **body):
        r = (c or self.robin).put(f"/api/profiles/{self.pid}/costs/mark", json=body, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def upload(self, name, content):
        up = self.robin.post(f"/api/profiles/{self.pid}/uploads", headers=H).json()["id"]
        r = self.robin.put(f"/api/profiles/{self.pid}/uploads/{up}/files", params={"path": name}, content=content, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/uploads/{up}/finish", headers=H).status_code, 200)
        return up

    def type_in(self, items, status=200):
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"items": items, "save": True}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    # ---------------------------------------------------------------- in order: export, typed, marks

    def test_1_export_and_claims(self):
        d, pays, claims = self.oop()
        c1, c2, c3 = (self.claim_id(d, k) for k in ("uhc:CL-1", "uhc:CL-2", "uhc:CL-3"))
        self.assertEqual({p["src"] for p in pays.values()}, {"records"})
        self.assertTrue(all(p["key"].startswith("pay:h:") for p in pays.values()), "export payments get content keys")
        # the $60 from the HSA card paid the office visit: matched by amount, date and a word of the provider's name
        self.assertEqual((pays[1]["claim"], pays[1]["match"], pays[1]["hsa"], pays[1]["hsaFrom"]), (c1, "auto", "HSA", "account"))
        self.assertEqual((claims[c1]["by"], claims[c1]["counted"]), ([1], 0.0), "a paid share isn't counted again")
        # $100 of a $250 share isn't the same amount: not matched, so the share is still counted
        self.assertEqual((pays[2]["claim"], claims[c2]["counted"], claims[c3]["counted"]), (None, 250.0, 40.0))
        self.assertIsNone(pays[0]["claim"], "a premium is never matched to a claim")
        self.assertIsNone(pays[0]["hsa"])
        # the rows themselves are served as imported
        self.assertEqual(d["outOfPocket"]["payments"], EXPORT)

    def test_2_typed_with_receipt_and_hsa(self):
        r = self.type_in([{"kind": "payment", "date": "2026-05-03", "payee": "Lakeside Clinic", "amount": "$40.00", "hsa": "IRA"}], 400)
        self.assertIn("account type", json.dumps(r))
        up = self.upload("receipt.pdf", RECEIPT)
        out = self.type_in([
            {"kind": "payment", "date": "2026-05-03", "payee": "Lakeside Clinic", "amount": "$40.00", "hsa": "FSA",
             "account": "FSA card", "upload": str(up), "file": "receipt.pdf"},
            # the same $60 the export already has, typed in again: counted once
            {"kind": "payment", "date": "2026-03-21", "payee": "Lakeside Clinic", "amount": "60", "hsa": "HSA"}])
        self.assertEqual([x["ok"] for x in out["items"]], [True, True], out)
        d, pays, claims = self.oop()
        typed = {i: p for i, p in pays.items() if p["src"] == "typed"}
        self.assertEqual(len(typed), 2)
        rows = d["outOfPocket"]["payments"]
        fsa = next(i for i in typed if rows[i]["amount"] == 40.0)
        again = next(i for i in typed if rows[i]["amount"] == 60.0)
        # the receipt is a document of its own, which the payment names
        rec = next(e for e in d["events"] if e["id"] == typed[fsa]["receipt"])
        self.assertEqual((rec["k"], rec["title"]), ("document", "Receipt: Lakeside Clinic"))
        url = d["details"][str(rec["id"])]["url"]
        self.assertRegex(url, rf"^api/profiles/{self.pid}/documents/")
        self.assertEqual(self.robin.get("/" + url).content, RECEIPT)
        c3 = self.claim_id(d, "uhc:CL-3")
        self.assertEqual((typed[fsa]["hsa"], typed[fsa]["hsaFrom"], typed[fsa]["claim"], typed[fsa]["match"]), ("FSA", "typed", c3, "auto"))
        self.assertEqual(claims[c3]["counted"], 0.0)
        # typed after the export: the export's is counted, this one points at it
        self.assertEqual((typed[again]["dup"], pays[1]["dup"], typed[again]["claim"]), (1, None, None))

    def test_3_marks(self):
        d, pays, claims = self.oop()
        c1, c2, c3 = (self.claim_id(d, k) for k in ("uhc:CL-1", "uhc:CL-2", "uhc:CL-3"))
        harbor = pays[2]["key"]
        # viewers can't; unknown targets are refused; the CSRF header is needed
        self.mark(403, c=self.kim, payment=harbor, hsa="HSA")
        self.mark(404, payment="pay:h:0000000000000000", hsa="HSA")
        self.mark(400, payment=harbor, event=c2, hsa="HSA")
        self.mark(400, event=c2, claim=c2)
        self.assertEqual(self.robin.put(f"/api/profiles/{self.pid}/costs/mark", json={"payment": harbor, "hsa": "HSA"}).status_code, 403)
        # the plan payment paid part of the MRI, by hand: what's left of its share is still counted   (owner OK 2026-12-24)
        r = self.robin.put(f"/api/profiles/{self.pid}/costs/mark", json={"payment": harbor, "claim": c2}, headers=H)
        page = self.robin.get(f"/api/profiles/{self.pid}/data")
        self.assertEqual(r.json()["mark"], {"claim": True})
        # #405: the reply carries the out-of-pocket part as the page reads it, and the records' revision after it
        self.assertEqual((r.json()["oop"], r.headers["X-Records-Rev"]), (page.json()["oop"], page.headers["X-Records-Rev"]))
        _, pays, claims = self.oop()
        self.assertEqual((pays[2]["claim"], pays[2]["match"], claims[c2]["by"], claims[c2]["counted"], claims[c2]["paid"]), (c2, "marked", [2], 150.0, 100.0))   # (owner OK 2026-12-24)
        # the HSA payment paid no claim: the office visit's share is counted again
        self.mark(payment=pays[1]["key"], claim=0)
        _, pays, claims = self.oop()
        self.assertEqual((pays[1]["claim"], claims[c1]["counted"]), (None, 60.0))
        self.mark(payment=pays[1]["key"], claim=-1)   # matched again
        _, pays, claims = self.oop()
        self.assertEqual((pays[1]["claim"], pays[1]["marked"]), (c1, False), "a mark left with nothing is removed")
        # tags: a claim's share, and a payment's account read overruled
        self.mark(event=c2, hsa="FSA")
        self.mark(payment=pays[1]["key"], hsa="none")
        _, pays, claims = self.oop()
        self.assertEqual((claims[c2]["hsa"], pays[1]["hsa"], pays[1]["hsaFrom"]), ("FSA", None, "marked"))
        self.mark(payment=pays[1]["key"], hsa="auto")
        # two payments, not one: both counted
        typed_again = next(i for i, p in pays.items() if p["dup"] == 1)
        self.mark(payment=pays[typed_again]["key"], same=False)
        _, pays, _ = self.oop()
        self.assertIsNone(pays[typed_again]["dup"])
        # the activity log says what was marked, never an amount or a payee
        log = self.robin.get(f"/api/profiles/{self.pid}/activity?action=edit").json()
        entries = [e["detail"] for e in (log["entries"] if isinstance(log, dict) else log) if (e.get("detail") or {}).get("action") == "cost"]
        self.assertTrue(entries, log)
        self.assertNotIn("Harbor", json.dumps(entries))
        self.assertIn({"action": "cost", "of": "payment", "claim": "claim"}, entries)
        # encrypted at rest; the target is a keyed hash
        db = dbm.connect()
        for r in db.execute("SELECT target, target_key, value FROM cost_marks"):
            self.assertTrue(r["target_key"].startswith(crypto.FIELD) and r["value"].startswith(crypto.FIELD))
            self.assertNotIn("uhc:", r["target"])
        db.close()

    def test_4_oop_never_stored_from_an_import(self):
        db = dbm.connect()
        with dbm.transaction(db):
            records.store(db, self.pid, {"source": "export zip", "events": [], "oop": {"payments": [{"i": 0, "src": "forged"}]}}, "dataset")
        db.close()
        d = self.data()
        self.assertNotIn("forged", json.dumps(d["oop"]))
        self.assertIn("oop", records.SERVED)

    def test_6_a_claim_merged_into_its_twin_counts_once(self):   # #924
        """The MRI's claim typed in from the paper EOB, then merged into the insurer's: one Costs row, the insurer's,
        its share counted once (the rows' sum and oop's); undoing the merge gives both rows back."""
        d = self.data()
        c2 = self.claim_id(d, "uhc:CL-2")
        mine = lambda d: [c for c in d["costs"] if c["id"] == c2]
        share = lambda d: round(sum(c["owe"] for c in d["costs"]), 2)
        before, counted = share(d), round(sum(c["counted"] for c in d["oop"]["claims"]), 2)
        out = self.type_in([{"kind": "claim", "date": "2026-04-10", "provider": IMAGING, "title": "MRI brain",
                             "billed": "1000", "paid": "750", "owe": "250", "insurer": "Example Health (fictional)",
                             "status": "Paid"}])
        self.assertEqual([x["ok"] for x in out["items"]], [True], out)
        d = self.data()
        typed = next(e["id"] for e in d["events"] if e["k"] == "claim" and e["id"] != c2 and e["t"][:10] == "2026-04-10")
        self.assertEqual(share(d), round(before + 250, 2), "two rows before the merge")
        r = self.robin.post(f"/api/profiles/{self.pid}/edits", json={"event": c2, "action": "merge", "other": typed}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        edit = r.json()["id"]
        d = self.data()
        self.assertEqual([(c["owe"], c["prov"], c["cat"]) for c in mine(d)], [(250.0, IMAGING, "Doctor visits")],
                         "one row, the insurer's")
        self.assertFalse([c for c in d["costs"] if c["id"] == typed])
        self.assertEqual(share(d), before, "your share counts the claim once")
        self.assertEqual([c["id"] for c in d["oop"]["claims"]].count(c2), 1)
        self.assertEqual(round(sum(c["counted"] for c in d["oop"]["claims"]), 2), counted)
        r = self.robin.delete(f"/api/profiles/{self.pid}/edits/{edit}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        d = self.data()
        self.assertEqual(len(mine(d)), 1)
        self.assertEqual(share(d), round(before + 250, 2), "both rows back once the merge is undone")
        self.assertEqual(len([c for c in d["costs"] if c["id"] == typed]), 1)

    def test_7_merged_rows_fold_once(self):   # #924, edits.apply on its own
        """A claim merged into another with a row of its own fills in what that lacks; into one with none (a visit),
        its row moves there; merged into one merged in turn, its row follows to the last."""
        from server import edits
        rows = [{"id": 1, "owe": 10.0, "prov": None}, {"id": 2, "owe": 10.0, "prov": "Clinic"}, {"id": 4, "owe": 5.0}]
        self.assertEqual(edits._fold_costs(rows, {2: 1}), [{"id": 1, "owe": 10.0, "prov": "Clinic"}, {"id": 4, "owe": 5.0}])
        self.assertEqual(edits._fold_costs(rows, {2: 3}), [rows[0], {"id": 3, "owe": 10.0, "prov": "Clinic"}, rows[2]])
        self.assertEqual(edits._fold_costs(rows, {2: 1, 1: 4}), [{"id": 4, "owe": 5.0, "prov": "Clinic"}],
                         "the first's row and the second's both fold into the last")

    def test_8_same_payment_only_with_evidence(self):   # #1193
        """oop.annotate on its own: two payments are one only with evidence they're the same one arriving two ways
        (typed and a file or records, two of the same day, the same reference), paired one to one, the nearest first;
        the same amount to the same payee on other days, typed in or in files of their own, are two payments."""
        def pay(d, payee, amount, memo=""):
            return {"d": d, "payee": payee, "amount": amount, "group": "Medical bills", "memo": memo, "account": ""}
        pays, imps = [], []

        def add(imp, *rows):
            pays.extend(rows)
            imps.extend([imp] * len(rows))
        add(1, pay("2026-03-02", "Riverside Physical Therapy", 30.0))     # typed after each visit, a save each
        add(2, pay("2026-03-04", "Riverside Physical Therapy", 30.0))
        add(3, pay("2026-03-06", "Riverside Physical Therapy", 30.0))
        add(4, pay("2026-05-04", "Northgate Allergy", 25.0))              # typed, then a file listing it and two more
        add(5, pay("2026-05-04", "NORTHGATE ALLERGY", 25.0), pay("2026-05-06", "NORTHGATE ALLERGY", 25.0),
            pay("2026-05-07", "NORTHGATE ALLERGY", 25.0))
        add(6, pay("2026-08-28", "Harbor Counseling", 20.0), pay("2026-08-31", "Harbor Counseling", 20.0))   # two months' files
        add(7, pay("2026-09-02", "Harbor Counseling", 20.0), pay("2026-09-04", "Harbor Counseling", 20.0))
        add(8, pay("2026-10-01", "Pine Dental", 90.0, "Ref 4471"))      # two files, the same reference, days apart
        add(9, pay("2026-10-03", "Pine Dental", 90.0, "REF 4471"))
        add(10, pay("2026-11-02", "Oak Imaging", 50.0))                  # two files listing the same day
        add(11, pay("2026-11-02", "OAK IMAGING", 50.0))
        add(12, pay("2026-06-28", "Elm Counseling", 20.0, "DEBIT CARD 4471"),   # two months' files, the card in every row
            pay("2026-06-30", "Elm Counseling", 20.0, "DEBIT CARD 4471"))
        add(13, pay("2026-07-02", "Elm Counseling", 20.0, "DEBIT CARD 4471"), pay("2026-07-04", "Elm Counseling", 20.0, "DEBIT CARD 4471"))
        add(14, pay("2026-04-06", "Birch Physical Therapy", 30.0, "HSA card 1234"))   # typed, each with the same note
        add(15, pay("2026-04-08", "Birch Physical Therapy", 30.0, "HSA card 1234"))
        add(16, pay("2026-04-10", "Birch Physical Therapy", 30.0, "HSA card 1234"))
        data = {"imports": {**{str(i): {"format": "manual"} for i in (1, 2, 3, 4, 14, 15, 16)},
                            **{str(i): {"format": "payments-csv"} for i in (5, 6, 7, 8, 9, 10, 11, 12, 13)}},
                "events": [], "costs": [], "outOfPocket": {"payments": pays}}
        db = dbm.connect()
        out = oop.annotate(db, 999999, data, imps)["oop"]
        db.close()
        dup = [p["dup"] for p in out["payments"]]
        self.assertEqual(dup[0:3], [None, None, None], "three copays typed in on three days are three payments")
        self.assertEqual(dup[3:7], [None, 3, None, None], "the typed one is the file's row of its day, and only that one")
        self.assertEqual(dup[7:11], [None, None, None, None], "two months' files: four payments")
        self.assertEqual(dup[11:15], [None, 11, None, 13], "the same reference; the same day in two files")
        self.assertEqual(dup[15:19], [None, None, None, None], "a memo on every row of two files is no reference")
        self.assertEqual(dup[19:22], [None, None, None], "a note typed on each payment is no reference")
        self.assertEqual((out["payments"][1]["twin"], out["payments"][3]["twin"]), (0, None),
                         "a payment that may be another is said so, to be marked the same")
        self.assertEqual({y["start"]: y["paid"] for y in out["years"]}["2026-01-01"], 90 + 75 + 80 + 90 + 50 + 80 + 90)

    def test_8b_typed_in_separately_and_said_the_same(self):   # #1193
        """The same amount typed in to the same payee on three days, in three saves: three payments, the tax-year
        report's too; a person can say two are the same payment, and then two again."""
        def tax():
            return self.robin.get(f"/api/profiles/{self.pid}/costs/tax-report", params={"year": 2026, "preview": 1}).json()
        before = tax()
        for d in ("2026-03-02", "2026-03-04", "2026-03-06"):
            self.type_in([{"kind": "payment", "date": d, "payee": "Riverside Physical Therapy (fictional)", "amount": "30"}])
        d, pays, _ = self.oop()
        rows = d["outOfPocket"]["payments"]
        mine = sorted((rows[i]["d"], i) for i in pays if "Riverside" in (rows[i].get("payee") or ""))
        self.assertEqual([pays[i]["dup"] for _, i in mine], [None, None, None])
        after = tax()
        self.assertEqual((after["count"] - before["count"], round(after["total"] - before["total"], 2)), (3, 90.0))
        first, second = mine[0][1], mine[1][1]
        self.assertEqual(pays[second]["twin"], first)
        self.mark(payment=pays[second]["key"], same=True)
        self.assertEqual(self.oop()[1][second]["dup"], first, "said the same payment")
        self.assertEqual(tax()["count"] - before["count"], 2)
        self.mark(payment=pays[second]["key"], same=False)
        self.assertIsNone(self.oop()[1][second]["dup"], "said two payments again")
        self.assertNotIn("same", self.mark(payment=pays[second]["key"], same="auto")["mark"])
        self.assertEqual((self.oop()[1][second]["dup"], self.oop()[1][second]["twin"]), (None, first), "worked out again")
        self.mark(422, payment=pays[second]["key"], same="maybe")
        for imp in {pays[i]["imp"] for _, i in mine}:   # undone, for the tests after
            self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{imp}/undo", headers=H).status_code, 200)

    def test_8c_a_second_copay_of_a_day_saved_on_purpose(self):
        """The same copay typed in again with "Save again what's already there": a second payment, counted, with a key of its
        own, so a tag on one isn't the other's; a payments file listing both is matched to them one to one. Undone, the
        first is as it was."""
        item = {"kind": "payment", "date": "2026-06-08", "payee": "Birch Copay Clinic (fictional)", "amount": "25"}

        def mine():
            d, pays, _ = self.oop()
            rows = d["outOfPocket"]["payments"]
            return [p for i, p in pays.items() if "BIRCH COPAY" in rows[i]["payee"].upper()]
        imps = [self.type_in([item])["import_id"]]
        try:
            for _ in range(2):
                r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"items": [item], "save": True, "keep_duplicates": True}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                imps.append(r.json()["import_id"])
            got = mine()
            self.assertEqual([(p["dup"], p["twin"]) for p in got], [(None, None)] * 3)
            self.assertEqual([p["key"].split(":")[3:] for p in got], [[], ["2"], ["3"]])
            self.mark(payment=got[1]["key"], hsa="HSA")
            self.assertEqual([p["hsa"] for p in mine()], [None, "HSA", None])
            self.mark(payment=got[1]["key"], hsa="auto")
            rows = b"Date,Paid to,Amount\n" + b"2026-06-08,BIRCH COPAY CLINIC 0423,25.00\n" * 2
            imps.append(self.saved(self.job(self.upload("copays.csv", rows))[0])["import_id"])
            self.assertEqual(sum(p["dup"] is None for p in mine()), 3)
        finally:
            for imp in reversed(imps):
                self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{imp}/undo", headers=H).status_code, 200)

    def test_5_matching_rules(self):
        """oop.annotate on its own: dates outside the window, other providers, refunds and premiums aren't matched."""
        data = {"imports": {"1": {"format": "sanguity-data"}},
                "events": [{"id": 1, "t": "2026-01-10T12:00:00", "k": "claim", "title": "Visit", "key": "a:1"},
                           {"id": 2, "t": "2026-01-10T12:00:00", "k": "claim", "title": "Visit", "key": "a:2"}],
                "costs": [{"id": 1, "d": "2026-01-10", "owe": 25.0, "prov": "Pine Ridge Clinic"},
                          {"id": 2, "d": "2026-01-10", "owe": 25.0, "prov": "Other Pediatrics"}],
                "outOfPocket": {"payments": [
                    {"d": "2025-12-01", "payee": "Pine Ridge", "amount": 25.0, "group": "Medical bills"},     # before the claim
                    {"d": "2026-01-12", "payee": "Pine Ridge", "amount": -25.0, "group": "Medical bills"},    # a refund
                    {"d": "2026-01-12", "payee": "Pine Ridge", "amount": 25.0, "group": "Health insurance premiums"},
                    {"d": "2026-01-15", "payee": "Pine Ridge Clinic", "amount": 25.0, "group": "Medical bills"}]}}
        db = dbm.connect()
        out = oop.annotate(db, 999999, data, [1, 1, 1, 1])["oop"]
        db.close()
        self.assertEqual([p["claim"] for p in out["payments"]], [None, None, None, 1], "only the one to the same provider, after it")
        self.assertEqual({c["id"]: c["counted"] for c in out["claims"]}, {1: 0.0, 2: 25.0})
        self.assertEqual(oop.words("Lakeside Clinic (fictional)"), {"lakeside"})

    def alone(self, costs, pays, marks=None, bills=()):
        """data["oop"] of these claims, payments [(day, payee, amount[, import])] and bills by themselves: no database."""
        from unittest import mock
        from server import costplan
        data = {"events": [{"id": c["id"], "t": c["d"] + "T12:00:00", "k": "claim", "title": "Visit", "key": f"a:{c['id']}"} for c in costs],
                "costs": costs, "outOfPocket": {"payments": [{"d": p[0], "payee": p[1], "amount": p[2], "group": "Medical bills", "key": f"p:{j}"}
                                                             for j, p in enumerate(pays)]}}
        kept = [{"id": j + 1, **costplan.check_bill(b)} for j, b in enumerate(bills)]
        with mock.patch.object(oop, "marks", lambda db, pid: marks or {}):   # weakened: what a person marked, given here instead of a database
            with mock.patch.object(costplan, "plans", lambda db, pid: []):   # weakened: no plan year on file, instead of an empty database
                with mock.patch.object(costplan, "bills", lambda db, pid: kept):   # weakened: the bills on file, checked by check_bill as saved ones are
                    return oop.annotate(None, 1, data, [p[3] if len(p) > 3 else 1 for p in pays])["oop"]

    def test_5e_a_claims_tag_stays_once_its_paid(self):
        """A share tagged HSA counts toward the HSA's total before its payment is here and after; a payment a person said
        is neither, or tagged otherwise, keeps what it says."""
        costs = [{"id": 1, "d": "2026-01-10", "owe": 90.0, "prov": "Pine Ridge Clinic"}]
        hsa = {"a:1": {"hsa": "HSA"}}
        paid = [("2026-01-20", "Pine Ridge", 90.0)]
        self.assertEqual(self.alone(costs, [], hsa)["years"][0]["hsa"], 90.0)
        o = self.alone(costs, paid, hsa)
        self.assertEqual((o["years"][0]["hsa"], o["payments"][0]["hsa"], o["payments"][0]["hsaFrom"]), (90.0, "HSA", "claim"))
        for said, want in (("", (0.0, 0.0)), ("FSA", (0.0, 90.0))):
            y = self.alone(costs, paid, {**hsa, "p:0": {"hsa": said}})["years"][0]
            self.assertEqual((y["hsa"], y["fsa"]), want)

    def test_5f_a_reversed_share_isnt_owed(self):
        """A claim reversed by one of its own number, with a corrected third: what's not yet paid is the corrected share, as
        the year's share is; a payment of the first pays it, and what's taken back never goes below nothing."""
        def c(i, owe, d="2026-01-10", prov="Pine Ridge Clinic"):
            return {"id": i, "d": d, "owe": owe, "prov": prov}
        three = [c(1, 100.0), c(2, -100.0), c(3, 80.0)]
        y = self.alone(three, [])["years"][0]
        self.assertEqual((y["share"], y["notPaid"], y["outOfPocket"]), (80.0, 80.0, 80.0))
        y = self.alone(three, [("2026-01-20", "Pine Ridge", 80.0)])["years"][0]
        self.assertEqual((y["notPaid"], y["outOfPocket"]), (0.0, 80.0))
        y = self.alone([c(1, 100.0), c(2, -30.0)], [])["years"][0]
        self.assertEqual(y["notPaid"], 70.0)
        y = self.alone([c(1, 40.0), c(2, -100.0), c(3, 55.0, prov="Oak Pediatrics"), c(4, 60.0, d="2026-01-11")], [])["years"][0]
        self.assertEqual(y["notPaid"], 115.0, "another provider's or another day's isn't touched")

    def test_5g_a_kind_of_care_in_common_is_no_name_in_common(self):
        """Two pharmacies, two physical therapists or "The Medical Center" beside an imaging center aren't one another: no
        claim is paid by the other's payment, nor a payment folded into it; the same name still is, however plain."""
        def c(prov, owe=10.0):
            return [{"id": 1, "d": "2026-04-10", "owe": owe, "prov": prov}]
        for prov, payee, paid in (("Cvs Pharmacy", "Walgreens Pharmacy", False), ("Harbor Imaging", "The Medical Center", False),
                                  ("Cvs Pharmacy", "CVS PHARMACY 0423", True), ("Physical Therapy", "PHYSICAL  THERAPY", True)):
            with self.subTest(payee):
                self.assertEqual(self.alone(c(prov), [("2026-04-11", payee, 10.0)])["payments"][0]["claim"], 1 if paid else None)
        for a, b, same in (("CVS Pharmacy", "WALGREENS PHARMACY", False), ("Valley Physical Therapy", "Summit Physical Therapy", False),
                           ("CVS Pharmacy", "CVS 0423", True), ("Physical Therapy", "Harbor Physical Therapy", True), ("Medical Center", "Harbor Medical Center", True)):
            with self.subTest(a):
                self.assertEqual(self.alone([], [("2026-04-10", a, 30.0, 1), ("2026-04-10", b, 30.0, 2)])["payments"][1]["dup"], 0 if same else None)
        bill = [{"service": "2026-04-10", "provider": "Valley Physical Therapy", "amount": 30}]
        self.assertIsNone(self.alone([], [("2026-04-12", "Summit Physical Therapy", 30.0)], bills=bill)["payments"][0]["bill"])

    def test_5h_a_bill_for_far_more_than_the_claim_was_billed_is_anothers(self):
        """A $500 bill two days from another visit's claim, billed $80, isn't lined up with it by itself, so it's counted; one
        for a little more than was billed still is, and one beside a claim with no amounts at all."""
        def lined(billed, amount, owe=20.0):
            costs = [{"id": 1, "d": "2026-03-04", "owe": owe, "billed": billed, "prov": "Pine Ridge Clinic"}]
            o = self.alone(costs, [], bills=[{"service": "2026-03-02", "provider": "Pine Ridge Clinic", "amount": amount}])
            return o["bills"][0]["claim"], o["years"][0]["notPaid"]
        self.assertEqual([lined(80.0, 500), lined(80.0, 95), lined(0.0, 500, 0.0)], [(None, 520.0), (1, 20.0), (1, 0.0)])

    def test_5h_one_bill_for_several_claims_is_counted_with_them(self):
        """A bill for several claims of a day isn't counted on top of their shares, and is lined up with the claim that asks
        enough for it where one does; what it asks beyond is none of the others' shares."""
        def c(i, owe, billed, d="2026-04-10", prov="Pine Ridge Clinic", **k):
            return {"id": i, "d": d, "owe": owe, "billed": billed, "paid": 10.0, "prov": prov, **k}
        for costs, amount, claim, owed in (([c(i, 100.0, 100.0) for i in (1, 2, 3)], 300, 1, 300.0), ([c(1, 20.0, 80.0), c(2, 460.0, 600.0)], 480, 2, 480.0),
                                           ([c(1, 30.0, 60.0), c(2, 120.0, 300.0, "2026-04-10")], 150, 2, 150.0), ([c(1, 20.0, 80.0), c(2, 460.0, 600.0, "2026-04-12")], 480, 1, 480.0),
                                           ([c(1, 20.0, 80.0), c(2, 460.0, 600.0, prov="Oak Dental")], 480, None, 960.0),
                                           ([c(1, 20.0, 80.0), c(2, 460.0, 600.0, "2026-04-20")], 480, None, 960.0)):
            with self.subTest(amount=amount, costs=costs):
                o = self.alone(costs, [], bills=[{"service": "2026-04-10", "provider": "Pine Ridge", "amount": amount}])
                self.assertEqual((o["bills"][0]["claim"], o["years"][0]["notPaid"]), (claim, owed))
        o = self.alone([c(1, 20.0, 80.0), c(2, 460.0, 600.0)], [], bills=[{"service": "2026-04-10", "provider": "Pine Ridge", "amount": 480}])
        self.assertEqual((o["bills"][0]["others"], o["bills"][0]["charge"]), (20.0, False))
        o = self.alone([c(1, 0.0, 0.0, status="Voided"), c(2, 50.0, 90.0)], [], bills=[{"service": "2026-04-10", "provider": "Pine Ridge", "amount": 70}])
        self.assertEqual(o["bills"][0]["claim"], 2, "a voided claim is no bill's")

    def test_5h_a_full_charge_asks_nothing_beyond_the_share(self):
        """A bill typed at all that was billed, on one claim or several of those days, is marked so; not where the plan
        covered none of it (denied, or no share and nothing paid)."""
        def charge(amount, *costs):
            return self.alone([{"id": i + 1, "d": "2026-04-10", "prov": "Pine Ridge Clinic", **c} for i, c in enumerate(costs)], [],
                              bills=[{"service": "2026-04-10", "provider": "Pine Ridge", "amount": amount}])["bills"][0]["charge"]
        a, b = {"billed": 1000.0, "paid": 600.0, "owe": 250.0}, {"billed": 500.0, "paid": 300.0, "owe": 60.0}
        self.assertEqual([charge(1000, a), charge(1500, a, b), charge(1000, {**a, "owe": 0.0}), charge(900, a)], [True, True, True, False])
        self.assertEqual([charge(1000, {**a, "status": s}) for s in ("Denied", "PROVIDER_DENIED", "Not covered")], [False] * 3)
        self.assertFalse(charge(1000, {**a, "owe": 0.0, "paid": 0.0}))

    def test_5g_a_name_that_says_only_the_kind_of_place(self):
        """"Pharmacy" or "Physical therapy" typed for a payment or a bill is the claim's of that kind; two that each have a
        name of their own, or say another kind, aren't, and a payment to the name itself comes first."""
        def paid(prov, payee, **k):
            return self.alone([{"id": 1, "d": "2026-04-10", "owe": 30.0, "prov": prov}], [("2026-04-11", payee, 30.0)], **k)["years"][0]["notPaid"]
        for prov, payee in (("Valley Physical Therapy", "Physical therapy"), ("Cvs Pharmacy", "Pharmacy"), ("Dental Care Associates", "DENTAL CARE ASSOC"),
                            ("Urgent Care Center", "URGENT CARE"), ("Mercy General Hospital", "Hospital"), ("Pharmacy", "CVS Pharmacy")):
            with self.subTest(payee):
                self.assertEqual(paid(prov, payee), 0.0)
        for prov, payee in (("Dental Care Associates", "Urgent Care"), ("Valley Physical Therapy", "Summit Physical Therapy"), ("Cvs Pharmacy", "Clinic"), ("Cvs Pharmacy", "Medical")):
            with self.subTest(payee):
                self.assertEqual(paid(prov, payee), 30.0)
        costs = [{"id": 1, "d": "2026-04-10", "owe": 30.0, "prov": "Cvs Pharmacy"}]
        o = self.alone(costs, [("2026-04-10", "Pharmacy", 30.0), ("2026-04-20", "CVS", 30.0)])
        self.assertEqual([p["claim"] for p in o["payments"]], [None, 1])
        o = self.alone(costs, [("2026-04-11", "Pharmacy", 10.0), ("2026-04-20", "Pharmacy", 20.0)], bills=[{"service": "2026-04-10", "provider": "Pharmacy", "amount": 30}])
        self.assertEqual((o["bills"][0]["claim"], o["years"][0]["notPaid"]), (1, 0.0), "a bill, and a share paid in parts, the same")

    def test_5i_a_claims_share_paid_in_parts_or_by_its_bill(self):
        """A share paid in instalments that add up to it, or by the amount of the bill lined up with it, is paid: counted once,
        as the payments, and no longer not yet paid. A sum short of it pays none of it, as before, and a payment said to
        pay no claim never does."""
        clinic = "Pine Ridge Clinic"

        def c(owe, i=1, d="2026-04-10"):
            return {"id": i, "d": d, "owe": owe, "billed": 1000.0, "prov": clinic}

        def b(amount):
            return [{"service": "2026-04-10", "provider": clinic, "amount": amount}]
        parts = [("2026-05-01", clinic, 100.0), ("2026-06-01", clinic, 150.0)]
        for costs, pays, bills, want in (([c(250.0)], parts, [], (250.0, 0.0)), ([c(250.0)], parts, b(250), (250.0, 0.0)),
                                         ([c(120.0)], [("2026-05-01", clinic, 125.0)], b(125), (125.0, 0.0)),
                                         ([c(200.0)], parts, b(250), (250.0, 0.0)),
                                         ([c(250.0)], parts[:1], [], (350.0, 250.0)), ([c(250.0)], [parts[0], ("2026-06-01", "Oak Dental", 150.0)], [], (500.0, 250.0)),
                                         ([c(0.0)], parts, b(250), (250.0, 0.0)),
                                         ([c(250.0), c(100.0, 2)], parts, [], (500.0, 250.0))):
            with self.subTest(costs=costs, bills=bills):
                o = self.alone(costs, pays, bills=bills)
                self.assertEqual((o["years"][0]["outOfPocket"], o["years"][0]["notPaid"]), want)
                if bills:
                    self.assertEqual((o["bills"][0]["paid"], sorted(o["bills"][0]["payments"])), (sum(p[2] for p in pays), list(range(len(pays)))))
        o = self.alone([c(250.0)], parts, {"p:0": {"claim": ""}})
        self.assertEqual((o["claims"][0]["by"], o["years"][0]["notPaid"]), ([], 250.0))

    def test_5j_a_share_paid_in_part_by_hand_leaves_the_rest(self):
        """Payments a person linked are added up: what they leave of the share is still owed, never below nothing, until they
        reach it or what its bills ask; a payment not linked that is exactly what's left settles it, and nothing else does."""
        clinic, hand = "Pine Ridge Clinic", {"claim": "a:1"}

        def c(owe=250.0, i=1, d="2026-04-10", prov=clinic):
            return {"id": i, "d": d, "owe": owe, "billed": 1000.0, "prov": prov}

        def b(amount, service="2026-04-10", provider=clinic, **k):
            return {"service": service, "provider": provider, "amount": amount, **k}

        def p(amount, d="2026-05-01", payee=clinic):
            return (d, payee, amount)
        one = {"p:0": hand}
        for what, costs, pays, marks, bills, want in (   # want: (out of pocket, not yet paid, paid for care)
                ("part", [c()], [p(100)], one, [], (250, 150, 100)),
                ("several add up", [c()], [p(100), p(60), p(90)], {f"p:{i}": hand for i in range(3)}, [], (250, 0, 250)),
                ("several, not all of it", [c()], [p(100), p(60)], {"p:0": hand, "p:1": hand}, [], (250, 90, 160)),
                ("more than the share", [c()], [p(300)], one, [], (300, 0, 300)),
                ("its bill asks less, reached", [c()], [p(200)], one, [b(200)], (200, 0, 200)),
                ("its bill asks less, not reached", [c()], [p(100)], one, [b(200)], (250, 150, 100)),
                ("its bill asks less, the rest not linked", [c()], [p(100), p(100, "2026-06-01")], one, [b(200)], (200, 0, 200)),
                ("two bills for it", [c()], [p(100)], one, [b(100, claim="a:1"), b(150, claim="a:1")], (250, 150, 100)),
                ("its bill asks more, the rest not linked", [c()], [p(100), p(200)], one, [b(300)], (300, 0, 300)),
                ("the rest not linked", [c()], [p(100), p(150)], one, [], (250, 0, 250)),
                ("the rest not linked, before it in the list", [c()], [p(150), p(100)], {"p:1": hand}, [], (250, 0, 250)),
                ("the rest not linked, in parts", [c()], [p(100), p(50), p(100, "2026-06-01")], one, [], (250, 0, 250)),
                ("the rest to another provider", [c()], [p(100), p(150, payee="Oak Dental")], one, [], (400, 150, 250)),
                ("the rest long after", [c()], [p(100), p(150, "2026-12-01")], one, [], (400, 150, 250)),
                ("the rest said to pay no claim", [c()], [p(100), p(150)], {**one, "p:1": {"claim": ""}}, [], (400, 150, 250)),
                ("another claim of the rest's amount", [c(), c(150.0, 2)], [p(100), p(150)], one, [], (400, 150, 250)),
                ("both of them paid", [c(), c(150.0, 2)], [p(100), p(150), p(150, "2026-05-02")], one, [], (400, 0, 400)),
                ("a refund linked too", [c()], [p(250), p(-50)], {"p:0": hand, "p:1": hand}, [], (200, 0, 200)),
                ("only a refund linked", [c()], [p(-50), p(250)], one, [], (200, 0, 200)),
                ("paid and refunded", [c()], [p(100), p(-100, "2026-05-09")], {"p:0": hand, "p:1": hand}, [], (250, 250, 0)),
                ("paid, refunded, paid again in part", [c()], [p(100), p(-100, "2026-05-09"), p(150, "2026-06-01")], {f"p:{i}": hand for i in range(3)}, [], (250, 100, 150)),
                ("all of it paid and refunded", [c()], [p(250), p(-250)], {"p:0": hand, "p:1": hand}, [], (250, 250, 0)),
                ("refunded, then all of it paid, not linked", [c()], [p(100), p(-100), p(250, "2026-06-01")], {"p:0": hand, "p:1": hand}, [], (250, 0, 250)),
                ("one more linked once matched in full", [c()], [p(250), p(40)], {"p:1": hand}, [], (290, 0, 290)),
                ("one more linked once matched in parts", [c()], [p(100), p(150), p(40)], {"p:2": hand}, [], (290, 0, 290)),
                ("one more linked once matched by its bill", [c()], [p(200), p(40)], {"p:1": hand}, [b(200)], (240, 0, 240)),
                ("one more linked once the rest was matched", [c()], [p(40), p(100), p(150)], {"p:1": hand, "p:0": hand}, [], (290, 0, 290)),
                ("two more linked once the rest was matched", [c()], [p(40), p(30), p(100), p(150)], {"p:2": hand, "p:0": hand, "p:1": hand}, [], (320, 0, 320)),
                ("a bill for the balance", [c()], [p(150)], one, [b(100)], (250, 100, 150)),
                ("a bill for the balance, more linked", [c()], [p(100), p(50, "2026-05-20")], {"p:0": hand, "p:1": hand}, [b(150)], (250, 100, 150)),
                ("a bill for the balance, more not linked", [c()], [p(100), p(50, "2026-05-20")], one, [b(150)], (300, 150, 150)),
                ("a bill for the balance, paid", [c()], [p(150), p(100, "2026-06-01")], one, [b(100)], (250, 0, 250)),
                ("a bill for half, half paid, not linked", [c()], [p(125)], {}, [b(125)], (125, 0, 125)),
                ("a bill for half, half paid", [c()], [p(125)], one, [b(125)], (125, 0, 125)),
                ("a refund before any payment", [c()], [p(-40, "2026-04-20"), p(250)], {"p:0": hand, "p:1": hand}, [], (210, 0, 210)),
                ("its bill brought down after a payment", [c()], [p(100), p(20)], {"p:0": hand, "p:1": hand}, [b(120)], (120, 0, 120)),
                ("reversed and sent again", [c(), c(-250.0, 2), c(240.0, 3)], [p(100)], one, [], (240, 140, 100)),
                ("reversed", [c(), c(-250.0, 2)], [p(100)], one, [], (100, 0, 100))):
            with self.subTest(what):
                o = self.alone(costs, pays, marks, bills)
                y = o["years"][0]
                self.assertEqual((y["outOfPocket"], y["notPaid"], y["paid"]), want)
                self.assertEqual(sum(x["counted"] for x in o["claims"]), want[1])
                for x in o["bills"]:   # a bill says what its claim's payments paid
                    self.assertEqual((x["paid"], x["payments"]), (o["claims"][0]["paid"], o["claims"][0]["by"]))
                if want[0] == 250 and want[1]:   # nothing overpaid: paid, left and taken back are the share
                    x = o["claims"][0]
                    self.assertEqual(x["paid"] + x["counted"] + x["back"], x["owe"])
        # an unlinked payment for part of it, as before: Sanguity can't tell
        self.assertEqual(self.alone([c()], [p(100)])["years"][0]["notPaid"], 250)
        # the claim's HSA tag: what's paid and what's left, each once
        o = self.alone([c()], [p(100)], {**one, "a:1": {"hsa": "HSA"}})
        self.assertEqual((o["years"][0]["hsa"], o["payments"][0]["hsaFrom"], o["claims"][0]["back"]), (250, "claim", 0))
        o = self.alone([c(), c(-30.0, 2)], [p(100)], one)
        self.assertEqual([(x["owe"], x["paid"], x["back"], x["counted"]) for x in o["claims"]], [(250, 100, 30, 120)])

    def test_5k_a_link_stays_when_its_payment_is_a_copy(self):
        """What a person said a payment paid stays once it's counted as an earlier copy of it: from another file, whichever came
        first, or said to be the same; what was said of the one counted wins."""
        claim, clinic = [{"id": 1, "d": "2026-04-10", "owe": 250.0, "prov": "Pine Ridge Clinic"}], "Pine Ridge Clinic"
        two = [("2026-05-01", clinic, 100.0, 1), ("2026-05-03", clinic, 100.0, 2)]
        hand, none = {"claim": "a:1"}, {"claim": ""}
        for said, left, paid in (({"p:1": {**hand, "same": True}}, 150, 1), ({"p:0": hand, "p:1": {"same": True}}, 150, 1),
                                 ({"p:0": none, "p:1": {**hand, "same": True}}, 250, None), ({"p:1": {**none, "same": True}}, 250, None)):
            with self.subTest(said):
                o = self.alone(claim, two, said)
                self.assertEqual((o["payments"][1]["dup"], o["years"][0]["notPaid"], o["payments"][0]["claim"]), (0, left, paid))
                self.assertEqual(o["payments"][0]["noClaim"], paid is None)

    def test_5l_the_order_links_are_kept_in(self):
        """A payment linked goes last among the marks; one only tagged since keeps its place."""
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        with dbm.transaction(db):
            pid = profiles.create_profile(db, "Order (fictional)", owner_id=uid)
            for key, said in (("a", {"hsa": "HSA"}), ("b", {"claim": "x"}), ("a", {"claim": "x"}), ("b", {"hsa": "FSA"}), ("a", {"hsa": None})):
                oop.set_mark(db, pid, uid, key, **said)
        self.assertEqual(list(oop.marks(db, pid).items()), [("b", {"claim": "x", "hsa": "FSA"}), ("a", {"claim": "x"})])
        db.close()

    def job(self, up):
        """An upload read into its preview, as the page's import does: the job's id and what it says."""
        r = self.robin.post(f"/api/profiles/{self.pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()["id"]
        for _ in range(600):
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            if j["state"] in ("preview", "done", "failed", "cancelled"):
                return jid, j
            time.sleep(0.05)
        self.fail("the job didn't finish")

    def saved(self, jid):
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/{jid}/confirm", json={"keep": []}, headers=H).status_code, 202)
        for _ in range(600):
            j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
            if j["state"] in ("done", "failed"):
                self.assertEqual(j["state"], "done", j)
                return j
            time.sleep(0.05)
        self.fail("the save didn't finish")

    def test_5b_a_firefly_payment_is_a_file_of_its_own_kind(self):   # #1164
        self.assertEqual([oop.source(f, k) for f, k in (("payments-firefly", ""), ("sanguity-data", "payments-firefly:h:1"),
                          ("payments-csv", ""), ("manual", "payments-firefly:h:1"), ("fhir", "x"))], ["firefly", "firefly", "file", "typed", "records"])
        data = {"imports": {"1": {"format": "payments-firefly"}, "2": {"format": "payments-csv"}},
                "events": [{"id": 1, "t": "2026-03-02T12:00:00", "k": "claim", "title": "Visit", "key": "a:1"}],
                "costs": [{"id": 1, "d": "2026-03-02", "owe": 40.0, "prov": CLINIC}],
                "outOfPocket": {"payments": [
                    {"d": "2026-03-02", "payee": CLINIC, "amount": 40.0, "group": "Medical bills", "account": "HSA – Fidelity (fictional)", "key": "payments-firefly:h:0000000000000001"},
                    {"d": "2026-03-02", "payee": "LAKESIDE CLINIC 0423", "amount": 40.0, "group": "Medical bills", "account": "Visa", "key": "payments-csv:h:0000000000000002"}]}}
        db = dbm.connect()
        try:
            out = oop.annotate(db, 999999, data, [1, 2])["oop"]["payments"]
        finally:
            db.close()
        self.assertEqual([(p["src"], p["claim"], p["hsa"], p["dup"]) for p in out], [("firefly", 1, "HSA", None), ("file", None, None, 0)],
                         "matched to the claim, tagged HSA by what paid it, the same payment from a CSV counted once")

    def test_5c_an_ofx_payment_is_a_file_of_its_own_kind(self):   # #1164, finance 4
        self.assertEqual([oop.source(f, k) for f, k in (("payments-ofx", ""), ("sanguity-data", "payments-ofx:h:1"), ("manual", "payments-ofx:h:1"))],
                         ["ofx", "ofx", "typed"])
        data = {"imports": {"1": {"format": "payments-ofx"}},
                "events": [{"id": 1, "t": "2026-03-02T12:00:00", "k": "claim", "title": "Visit", "key": "a:1"}],
                "costs": [{"id": 1, "d": "2026-03-02", "owe": 40.0, "prov": CLINIC}],
                "outOfPocket": {"payments": [
                    {"d": "2026-03-02", "payee": "LAKESIDE CLINIC (FICTIONAL)", "amount": 40.0, "group": "Medical bills", "account": "Card …0921",
                     "key": "payments-ofx:h:0000000000000001"}]}}
        db = dbm.connect()
        try:
            out = oop.annotate(db, 999999, data, [1])["oop"]["payments"]
        finally:
            db.close()
        self.assertEqual([(p["src"], p["claim"], p["hsa"]) for p in out], [("ofx", 1, None)],
                         "matched to the claim; a card's label says no HSA or FSA, so it isn't tagged")

    def test_5d_a_qif_payment_is_a_file_of_its_own_kind(self):   # #1164, finance 5
        self.assertEqual([oop.source(f, k) for f, k in (("payments-qif", ""), ("sanguity-data", "payments-qif:h:1"), ("manual", "payments-qif:h:1"))],
                         ["qif", "qif", "typed"])
        data = {"imports": {"1": {"format": "payments-qif"}},
                "events": [{"id": 1, "t": "2026-03-02T12:00:00", "k": "claim", "title": "Visit", "key": "a:1"}],
                "costs": [{"id": 1, "d": "2026-03-02", "owe": 40.0, "prov": CLINIC}],
                "outOfPocket": {"payments": [
                    {"d": "2026-03-02", "payee": "LAKESIDE CLINIC (FICTIONAL)", "amount": 40.0, "group": "Medical bills", "account": "HSA Card …0921",
                     "key": "payments-qif:h:0000000000000001"}]}}
        db = dbm.connect()
        try:
            out = oop.annotate(db, 999999, data, [1])["oop"]["payments"]
        finally:
            db.close()
        self.assertEqual([(p["src"], p["claim"], p["hsa"]) for p in out], [("qif", 1, "HSA")],
                         "matched to the claim, and tagged HSA by its account's name")

    def test_9_a_payments_spreadsheet(self):
        """#1163: a payments CSV uploaded: its columns matched, a preview of its payments, saved as "From a payments
        file you uploaded" (an HSA card tags HSA, a premium kept apart), the same file again adding only what's new,
        and undone like any import"""
        rows = ("Date,Paid to,Amount,Paid with,Memo\n2026-09-02,Harbor Physical Therapy (fictional),35.00,HSA card,Copay\n"
                "2026-09-03,Example Health (fictional),186.00,Checking,Monthly insurance premium\n")
        jid, j = self.job(self.upload("payments.csv", rows.encode()))
        self.assertEqual((j["state"], j["importer"], j["counts"]["payments"]), ("preview", "payments-csv", 2), j)
        self.assertEqual([s["title"] for s in j["samples"]["payments"]], ["Example Health (fictional) · $186.00", "Harbor Physical Therapy (fictional) · $35.00"])
        first = self.saved(jid)
        d, pays, _ = self.oop()
        mine = [p for p in pays.values() if p["src"] == "file"]
        self.assertEqual(sorted((d["outOfPocket"]["payments"][p["i"]]["payee"], p["hsa"], p["premium"]) for p in mine),
                         [("Example Health (fictional)", None, True), ("Harbor Physical Therapy (fictional)", "HSA", False)])
        # the same export again with a later row: only that one is new, the two already here said as duplicates
        jid, j = self.job(self.upload("payments-later.csv", (rows + "2026-10-01,Corner Pharmacy (fictional),9.99,Visa,\n").encode()))
        self.assertEqual((j["counts"]["payments"], j["duplicates"]["other"]), (1, 2), j)
        self.assertEqual(sorted(i["title"] for i in j["duplicates"]["items"]),
                         ["Example Health (fictional) · $186.00", "Harbor Physical Therapy (fictional) · $35.00"])
        second = self.saved(jid)
        self.assertEqual(sum(1 for p in self.oop()[1].values() if p["src"] == "file"), 3)
        for done in (second, first):
            r = self.robin.post(f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse([p for p in self.oop()[1].values() if p["src"] == "file"], "undone, its payments are gone")

    def test_9_b_an_older_imports_payments_found_again_after_1956(self):
        """#1956: payments a payments spreadsheet saved before long numbers were masked are found as here when the same
        file is uploaded again (by the key they had, kept as "before" while the review waits), and "before" is never
        saved: the new import holds only the masked text."""
        from server.importers._claims import hkey
        card = "CORNER PHARMACY (FICTIONAL) CARD 4111111111111111"
        old = [{"d": "2026-03-04", "payee": card, "group": "Pharmacy", "amount": 12.5, "account": "", "memo": "", "est": False,
                "key": hkey("payments-csv", "2026-03-04", card, "12.50", "", "")},
               {"d": "2026-03-02", "payee": "LAKESIDE CLINIC (FICTIONAL) COPAY", "group": "Medical bills", "amount": 40.0, "account": "",
                "memo": "", "est": False, "key": hkey("payments-csv", "2026-03-02", "LAKESIDE CLINIC (FICTIONAL) COPAY", "40.00", "", "")}]
        db = dbm.connect()
        with dbm.transaction(db):
            first = records.store(db, self.pid, {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": old}},
                                  "upload", fmt="payments-csv")
        db.close()
        second = None
        try:
            rows = ("Date,Description,Amount\n2026-03-04,CORNER PHARMACY (FICTIONAL) CARD 4111111111111111,-12.50\n"
                    "2026-03-02,LAKESIDE CLINIC (FICTIONAL) COPAY,-40.00\n2026-03-20,NORTHFIELD DENTAL (FICTIONAL) REF 000099990921,-95.00\n")
            jid, j = self.job(self.upload("bank-1956.csv", rows.encode()))
            self.assertEqual((j["counts"]["payments"], j["duplicates"]["other"]), (1, 2), j)
            second = self.saved(jid)["import_id"]
            db = dbm.connect()
            meta = json.dumps(records._dec(db.execute("SELECT meta FROM imports WHERE id=?", (second,)).fetchone()[0]), ensure_ascii=False)
            db.close()
            self.assertIn("NORTHFIELD DENTAL (FICTIONAL) REF …0921", meta)
            self.assertEqual([x for x in ("000099990921", '"before"') if x in meta], [])
        finally:
            for iid in (second, first):
                if iid is not None:
                    r = self.robin.post(f"/api/profiles/{self.pid}/imports/{iid}/undo", headers=H)
                    self.assertEqual(r.status_code, 200, r.text)

    def test_91_marks_on_a_claim_without_a_source_key_survive_its_corrections(self):   # #1190
        """A claim without a source key (the setup build's, the demo's): its HSA tag, a payment said to be for it and a
        bill lined up with it stay on it once it's renamed or its date fixed; a mark kept under its title as shown (as
        Costs kept them before) is still found."""
        from server import edits
        ev, row = claim(1, None, "2026-07-01", "Physical therapy", CLINIC, 75.0)
        ev.pop("key")
        db = dbm.connect()
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [ev], "details": {}, "labs": [], "costs": [row],
                                               "outOfPocket": {"payments": [{"d": "2026-09-01", "payee": "Someone else", "group": "Medical bills",
                                                                             "amount": 75.0, "account": "Visa", "memo": "PT 1190"}]}}, "build")
        db.close()
        d = self.data()
        pt = next(e["id"] for e in d["events"] if e["title"] == "Physical therapy")
        pay = next(p for p in d["oop"]["payments"] if d["outOfPocket"]["payments"][p["i"]].get("memo") == "PT 1190")
        bill = self.robin.post(f"/api/profiles/{self.pid}/costs/bills", json={"service": "2026-07-01", "provider": CLINIC, "amount": 75.0, "claim": pt}, headers=H)
        self.assertEqual(bill.status_code, 201, bill.text)
        try:
            self.mark(event=pt, hsa="FSA")
            self.mark(payment=pay["key"], claim=pt)

            def said():
                d = self.data()
                c = next(c for c in d["oop"]["claims"] if c["id"] == pt)
                p = next(p for p in d["oop"]["payments"] if p["key"] == pay["key"])
                b = next(b for b in d["oop"]["bills"] if b["provider"] == CLINIC and b["service"] == "2026-07-01")
                return c["hsa"], c["marked"], p["claim"] == pt, p["match"], b["claim"] == pt
            self.assertEqual(said(), ("FSA", True, True, "marked", True))
            for body in ({"action": "rename", "title": "PT evaluation"}, {"action": "date", "t": "2026-07-02"}):
                r = self.robin.post(f"/api/profiles/{self.pid}/edits", json={"event": pt, **body}, headers=H)
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual(said(), ("FSA", True, True, "marked", True), body["action"])
            db = dbm.connect()   # a mark kept under the claim as shown, as Costs kept them before #1190
            shown = edits.content_key("claim", "2026-07-02T00:00:00", "PT evaluation")
            with dbm.transaction(db):
                db.execute("DELETE FROM cost_marks WHERE profile_id=?", (self.pid,))
                oop.set_mark(db, self.pid, None, shown, hsa="HSA")
            db.close()
            self.assertEqual(said()[:2], ("HSA", True))
        finally:
            db = dbm.connect()
            with dbm.transaction(db):
                db.execute("DELETE FROM cost_marks WHERE profile_id=?", (self.pid,))
                db.execute("DELETE FROM edits WHERE profile_id=?", (self.pid,))
                records.drop(db, self.pid, [iid])
            db.close()
            for b in self.data()["oop"]["bills"]:
                if b["provider"] == CLINIC and b["service"] == "2026-07-01":
                    self.assertEqual(self.robin.delete(f"/api/profiles/{self.pid}/costs/bills/{b['id']}", headers=H).status_code, 200)
    def test_92_a_payment_counted_once_is_counted_once_after_its_export_is_loaded(self):   # #1190
        """A payment typed in, typed again the next day in another sitting and then in a payments file uploaded: the
        file's is the first one's (they came two ways), the second typed one has no evidence it's the same (#1193), so
        two are counted; the profile's Export everything loaded into another profile (one import) counts the same
        there too, and its export loaded again adds nothing."""
        from server import profiles as prof
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        a, b = (prof.create_profile(db, f"Moving {n} (fictional)", owner_id=uid) for n in ("from", "to"))
        db.close()
        self.pid = a
        self.type_in([{"kind": "payment", "date": "2026-03-21", "payee": CLINIC, "amount": "$60.00"}])
        self.type_in([{"kind": "payment", "date": "2026-03-22", "payee": CLINIC, "amount": "$60.00"}])
        self.saved(self.job(self.upload("bank.csv", b"Date,Paid to,Amount,Paid with,Memo\n2026-03-21,LAKESIDE CLINIC 0423,60.00,Visa,\n"))[0])

        def counted():
            d, pays, _ = self.oop()
            return sorted(d["outOfPocket"]["payments"][p["i"]]["amount"] for p in pays.values() if p["dup"] is None), len(pays)
        self.assertEqual(counted(), ([60.0, 60.0], 3))
        r = self.robin.get(f"/api/profiles/{a}/export")
        self.assertEqual(r.status_code, 200)
        self.pid = b
        for n in range(2):
            jid, j = self.job(self.upload("export.zip", r.content))
            self.assertEqual((j["state"], j["importer"], bool(j.get("new"))), ("preview", "sanguity", n == 0), j)
            if n == 0:
                self.saved(jid)
            self.assertEqual(counted(), ([60.0, 60.0], 3))

    def test_93_an_export_with_costs_loads_back_and_a_refund_pays_no_bill(self):   # #1355 review
        """Export everything with a bill, payments (one a refund) and marks on them loads into another profile, saves
        and loads again; a payment can't be said to have paid a bill by hand (a "bill" in a mark changes nothing), and a
        refund (a negative payment) is never a bill's payment."""
        from server import profiles as prof
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        a, b = (prof.create_profile(db, f"Costs {n} (fictional)", owner_id=uid) for n in ("from", "to"))
        db.close()
        self.pid = a
        csv = ("Date,Payee,Amount,Account,Memo\n10/02/2026,Bayview Surgery (fictional),-270.00,Checking,Bill\n"
               "10/09/2026,Bayview Surgery (fictional),50.00,Checking,Refund\n")
        self.saved(self.job(self.upload("oct.csv", csv.encode()))[0])
        r = self.robin.post(f"/api/profiles/{a}/costs/bills", json={"service": "2026-10-01", "provider": "Bayview Surgery (fictional)", "amount": 300}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        d = self.data()
        bill = d["oop"]["bills"][0]
        rows = d["outOfPocket"]["payments"]
        refund = next(p for p in d["oop"]["payments"] if rows[p["i"]]["amount"] < 0 and abs(rows[p["i"]]["amount"]) == 50)
        paid = next(p for p in d["oop"]["payments"] if abs(rows[p["i"]]["amount"]) == 270)
        for p in (refund, paid):   # a "bill" says nothing the Costs tab keeps: only the tag below is marked
            out = self.mark(payment=p["key"], bill=bill["id"], hsa="HSA")
            now = {x["key"]: x for x in out["oop"]["payments"]}[p["key"]]
            self.assertEqual((now["bill"], now["hsa"]), (None, "HSA"), "no hand match to a bill")
        self.mark(payment=paid["key"], claim=0)
        x = {y["id"]: y for y in self.data()["oop"]["bills"]}[bill["id"]]
        self.assertEqual((x["paid"], x["payments"], x["left"]), (0.0, [], 300.0), "a refund and a part-paid sum pay nothing")
        r = self.robin.get(f"/api/profiles/{a}/export")
        self.assertEqual(r.status_code, 200)
        self.pid = b
        for n in range(2):
            jid, j = self.job(self.upload("export.zip", r.content))
            self.assertEqual((j["state"], j["importer"]), ("preview", "sanguity"), j)
            self.assertEqual((j["restores"].get("costBills"), j["restores"].get("corrections", 0) >= 2), (1, True), j)
            if n == 0:
                self.saved(jid)
        got = self.data()
        self.assertEqual(len(got["oop"]["bills"]), 1)
        self.assertEqual(sorted(p["hsa"] for p in got["oop"]["payments"]), ["HSA", "HSA"])

    def test_94_an_hsa_tag_leaves_claim_matching_as_it_was(self):   # #1410
        """A payment that paid a bill, tagged HSA, read as "No claim" in its editor (any mark and no claim), so saving
        the editor said it paid no claim, and a claim imported later wasn't matched: its share was counted twice (out of
        pocket and not yet paid). Each payment says whether a person chose No claim (noClaim), apart from its other
        marks; tagged HSA (the tag alone, as the editor sends it), a claim typed in after is matched to it."""
        from server import profiles as prof
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        self.pid = prof.create_profile(db, "Costs HSA (fictional)", owner_id=uid)
        db.close()
        prov = "Cedar Dental (fictional)"
        self.type_in([{"kind": "payment", "date": "2026-09-10", "payee": prov, "amount": "80"}])
        r = self.robin.post(f"/api/profiles/{self.pid}/costs/bills", json={"service": "2026-09-01", "provider": prov, "amount": 80}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        bill = self.data()["oop"]["bills"][0]
        pay = self.data()["oop"]["payments"][0]
        self.assertEqual((pay["bill"], pay["claim"], pay["noClaim"]), (bill["id"], None, False), "it paid the bill")
        now = self.mark(payment=pay["key"], hsa="HSA")["oop"]["payments"][0]
        self.assertEqual((now["hsa"], now["marked"], now["claim"], now["noClaim"]), ("HSA", True, None, False),
                         "tagged HSA: marked, but no claim was chosen")
        now = self.mark(payment=pay["key"], claim=0)["oop"]["payments"][0]
        self.assertEqual((now["hsa"], now["noClaim"]), ("HSA", True), "No claim chosen")
        now = self.mark(payment=pay["key"], claim=-1)["oop"]["payments"][0]
        self.assertEqual((now["hsa"], now["noClaim"]), ("HSA", False), "worked out again; the tag kept")
        self.type_in([{"kind": "claim", "date": "2026-09-01", "provider": prov, "title": "Cleaning", "billed": "200", "paid": "120", "owe": "80"}])
        d = self.data()
        cid = next(e["id"] for e in d["events"] if e["k"] == "claim")
        p, c = d["oop"]["payments"][0], {x["id"]: x for x in d["oop"]["claims"]}[cid]
        self.assertEqual((p["claim"], p["match"], p["hsa"], c["counted"], c["by"]), (cid, "auto", "HSA", 0.0, [p["i"]]),
                         "the claim imported later is paid by it: its share counted once, as the payment")

    def test_95_amounts_past_any_bill(self):   # release 0.3.0 security pass
        """Two claims owing 1e308, or 18 payments of 1e307 in a year, in an imported data.json: their sums were
        Infinity, which the data's reply held and the page's JSON reader can't read, so the profile wouldn't open. An
        amount past oop.MAX_MONEY ($1,000,000,000,000, far past any bill) is read as none, the way a word is; typed in
        or in a payments or claims spreadsheet it is refused in words."""
        from server import profiles as prof
        from server.importers import _claims
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        self.pid = prof.create_profile(db, "Costs huge (fictional)", owner_id=uid)
        db.close()
        claims = [claim(20 + j, f"fict:CL-{j}", d, "Visit", CLINIC, 1.0)
                  for j, d in enumerate(("2026-03-02", "2026-04-10", "2026-05-01"))]
        events = [e for e, _ in claims]
        costs = [dict(c, billed=owe, paid=0.0, owe=owe) for (_, c), owe in zip(claims, (1e308, 1e308, 40.0))]
        pays = [{"d": "2026-06-02", "payee": f"Payee {j} (fictional)", "group": "Medical bills", "amount": 1e307,
                 "account": "Visa", "memo": "", "est": False} for j in range(18)]
        pays.append({"d": "2026-06-03", "payee": "Corner Pharmacy (fictional)", "group": "Pharmacy", "amount": 15.0,
                     "account": "Visa", "memo": "", "est": False})
        built = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional", "events": events, "details": {}, "labs": [],
                 "costs": costs, "upcoming": [], "problems": [], "milestones": [], "outOfPocket": {"payments": pays}}
        jid, j = self.job(self.upload("data.json", json.dumps(built).encode()))
        self.assertEqual((j["state"], j["importer"]), ("preview", "sanguity"), j)
        self.saved(jid)

        def strict(x):
            raise ValueError(f"not JSON a browser reads: {x}")
        r = self.robin.get(f"/api/profiles/{self.pid}/data")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.text, parse_constant=strict)   # Infinity and NaN raise
        y = next(y for y in d["oop"]["years"] if y["start"].startswith("2026"))
        self.assertEqual((y["share"], y["paid"], y["notPaid"]), (40.0, 15.0, 40.0), "only the amounts that can be bills")
        # and the rows the page adds up itself (Costs' and the Overview's sums) hold none for them, not 1e308
        self.assertEqual(sorted((c["billed"], c["owe"]) for c in d["costs"] if c["owe"] != 40.0), [(None, None), (None, None)])
        self.assertEqual(sorted(p["amount"] or 0 for p in d["outOfPocket"]["payments"]), [0] * 18 + [15.0])
        self.assertEqual(sum(p["amount"] is None for p in d["outOfPocket"]["payments"]), 18)

        # typed in: refused in words
        for item in ({"kind": "payment", "date": "2026-05-03", "payee": "Lakeside Clinic", "amount": "2000000000000"},
                     {"kind": "claim", "date": "2026-05-03", "provider": CLINIC, "title": "Visit", "billed": "1e13", "paid": "0", "owe": "1e13"}):
            with self.subTest(item):
                out = json.dumps(self.type_in([item], 400))
                self.assertIn("too large", out)
        # a payments spreadsheet's row of one: left out, said why
        rows = "Date,Paid to,Amount\n2026-09-02,Harbor Physical Therapy (fictional),35.00\n2026-09-03,Example Health (fictional),1e307\n"
        _, j = self.job(self.upload("payments.csv", rows.encode()))
        self.assertEqual(j["counts"]["payments"], 1, j)
        self.assertIn("too large", json.dumps(j["warnings"]))
        # a claims spreadsheet's: the same
        rows = ("Date,Provider,Billed,Plan paid,You owe\n2026-09-02,Lakeside Clinic (fictional),100,60,40\n"
                "2026-09-03,Lakeside Clinic (fictional),1e308,0,1e308\n")
        _, j = self.job(self.upload("claims.csv", rows.encode()))
        self.assertEqual(j["counts"]["kinds"], {"claim": 1}, j)
        self.assertIn("too large", json.dumps(j["warnings"]))
        # an insurer's claims file: left out, and said (test_importer_claims)
        self.assertEqual((_claims.money(1e308), _claims.money("2000000000000"), _claims.money(-1e13), _claims.money(12.5)),
                         (None, None, None, 12.5))

    def test_96_a_tax_report_loaded_as_a_picture_is_refused(self):   # #1484
        """An imported HTML record's <img src="…/costs/tax-report?year=…"> loaded the report as a picture, and so
        logged an export in the activity of whoever opened it: a request the browser says is for anything but a page
        or a fetch (Sec-Fetch-Dest) is refused, and nothing is logged; a page's, a fetch's and one that doesn't say are
        as before."""
        def exports():
            db = dbm.connect()
            try:
                return db.execute("SELECT COUNT(*) FROM activity WHERE action='export' AND profile_id=?", (self.pid,)).fetchone()[0]
            finally:
                db.close()
        url = f"/api/profiles/{self.pid}/costs/tax-report"
        before = exports()
        for dest in ("image", "iframe", "style", "script", "font", "video", "object", "embed"):
            r = self.robin.get(url, params={"year": 2026}, headers={"Sec-Fetch-Dest": dest})
            self.assertEqual(r.status_code, 403, dest)
            self.assertNotIn(b"PK", r.content[:2])
        self.assertEqual(exports(), before, "a refused report logs nothing")
        for dest in ("document", "empty", None):
            r = self.robin.get(url, params={"year": 2026}, headers={"Sec-Fetch-Dest": dest} if dest else {})
            self.assertEqual((r.status_code, r.content[:2]), (200, b"PK"), dest)
        self.assertEqual(exports(), before + 3)
        r = self.robin.get(url, params={"year": 2026, "preview": 1}, headers={"Sec-Fetch-Dest": "empty"})   # the page's preview
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(exports(), before + 3)

    def test_9b_a_payments_spreadsheet_with_both_signs(self):
        """#1199: a budgeting app's export (money out negative) saved, then one overlapping it with a refund row: only
        the new payment and the refund are new, the rest already here; the review says how it read the signs, and
        reads them the other way when asked (and back), never for a file it didn't list"""
        march = ("Date,Payee,Amount,Account,Memo\n03/02/2026,Lakeside Clinic (fictional),-40.00,HSA debit card,Copay\n"
                 "03/10/2026,Northfield General (fictional),-750.00,Checking,Hospital bill\n")
        jid, j = self.job(self.upload("march.csv", march.encode()))
        self.assertEqual((j["counts"]["payments"], j["signs"]), (2, None), j)
        first = self.saved(jid)
        june = march + "06/01/2026,Corner Pharmacy (fictional),10.00,FSA card,Refund\n06/12/2026,Lakeside Clinic (fictional),-55.00,HSA debit card,Copay\n"
        jid, j = self.job(self.upload("june.csv", june.encode()))
        self.assertEqual((j["counts"]["payments"], j["duplicates"]["other"]), (2, 2), j)
        self.assertEqual(j["signs"], {"june.csv": {"out": "negative", "payments": 3, "refunds": 1, "chosen": False}})
        url = f"/api/profiles/{self.pid}/jobs/{jid}/reread"
        for bad in ({"other.csv": "positive"}, {"june.csv": "sideways"}, {}):
            self.assertEqual(self.robin.post(url, json={"money_out": bad}, headers=H).status_code, 400, bad)
        self.assertEqual(self.kim.post(url, json={"money_out": {"june.csv": "positive"}}, headers=H).status_code, 403, "a viewer can't")

        def again(sign):
            self.assertEqual(self.robin.post(url, json={"money_out": {"june.csv": sign}}, headers=H).status_code, 202)
            for _ in range(600):
                j = self.robin.get(f"/api/profiles/{self.pid}/jobs/{jid}").json()
                if j["state"] == "preview" and j.get("signs", {}).get("june.csv", {}).get("chosen"):
                    return j
                time.sleep(0.05)
            self.fail("not read again")
        j = again("positive")
        self.assertEqual((j["counts"]["payments"], j["duplicates"]["other"], j["signs"]["june.csv"]["out"]), (4, 0, "positive"), j)
        j = again("negative")
        self.assertEqual((j["counts"]["payments"], j["duplicates"]["other"], j["signs"]["june.csv"]["refunds"]), (2, 2, 1), j)
        second = self.saved(jid)
        d, pays, _ = self.oop()
        mine = sorted(d["outOfPocket"]["payments"][p["i"]]["amount"] for p in pays.values() if p["src"] == "file")
        self.assertEqual(mine, [-10.0, 40.0, 55.0, 750.0], "each payment once, the refund a refund")
        self.assertEqual(self.robin.post(url, json={"money_out": {"june.csv": "positive"}}, headers=H).status_code, 409, "saved: not read again")
        for done in (second, first):
            self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200)


def _many_bills(n, amount=10.0, bill=1000.01):
    """n payments of amount and n bills of bill + j, one day and one provider, through oop._pay_bills: how many of
    each were matched."""
    day = oop._day("2026-03-01")
    counted = [{"i": i, "claim": None, "premium": False, "bill": None, "_day": day, "_amt": amount, "_p": {"payee": CLINIC}}
               for i in range(n)]
    bills = [{"id": j, "claim": None, "service": "2026-03-01", "provider": CLINIC, "amount": round(bill + j, 2),
              "payments": [], "paid": 0.0} for j in range(n)]
    oop._pay_bills(counted, bills)
    return sum(p["bill"] is not None for p in counted), sum(bool(b["payments"]) for b in bills)


class ManyBills(unittest.TestCase):
    def test_paid_bills_within_a_bound(self):
        """Matching payments to bills runs on every read of the profile: 1,200 payments and 1,200 bills of one day and
        provider (a 198 KB export, its bills loaded past the 2,000 typed in) took 26 s each time, each bill looking
        through every payment beside every bill."""
        from tests import bounded
        r = bounded.run(_many_bills, 1200, cpu_seconds=2, seconds=120)
        self.assertTrue(r.ok, r)
        self.assertEqual(r.value, (0, 0), "$10 payments never add up to $1,000.01")
        r = bounded.run(_many_bills, 1200, 10.0, 100.0, cpu_seconds=2, seconds=120)
        self.assertTrue(r.ok, r)
        # oldest first: $100 takes ten, $110 eleven ... $490 forty-nine (1,180 payments); $101 and the like none
        self.assertEqual(r.value, (1180, 40))


def _crowd(n_pays, n_claims, n_bills, came="one"):
    """n_pays payments of $50, n_claims claims owing $50 and n_bills bills of $100, all of one day and one provider,
    through oop.annotate (marks, plan years and bills stubbed, as no database is used): how many payments were folded
    into another, matched to a claim and to a bill, and how many bills were lined up with a claim. came: "one" (all
    from one import; "short" of $7 each; "kind" and the bills to "Clinic" alone), "own" (each from an import of its own) or "via" (one import, each from an export of its own)."""
    from server import costplan
    oop.marks = lambda db, pid: {}
    costplan.plans = lambda db, pid: []
    kept = [{"id": j, "service": "2025-01-01", "provider": "Clinic" if came == "kind" else CLINIC, "amount": 100.0, "claim": None} for j in range(n_bills)]
    costplan.bills = lambda db, pid: kept
    events = [{"id": j, "k": "claim", "d": "2025-01-01", "t": "x", "key": f"k{j}"} for j in range(n_claims)]
    costs = [{"id": j, "d": "2025-01-01", "owe": 50.0, "billed": 50.0, "prov": CLINIC, "status": "Paid"} for j in range(n_claims)]
    pays = [{"d": "2025-01-01", "amount": 7.0 if came == "short" else 50.0, "payee": "Clinic" if came == "kind" else CLINIC, "key": f"p{j}", **({oop.VIA: f"v{j}"} if came == "via" else {})}
            for j in range(n_pays)]
    data = {"events": events, "costs": costs, "outOfPocket": {"payments": pays}, "imports": {}}
    o = oop.annotate(None, 1, data, list(range(n_pays)) if came == "own" else [1] * n_pays)["oop"]
    return (sum(p["dup"] is not None for p in o["payments"]), sum(p["claim"] is not None for p in o["payments"]),
            sum(p["bill"] is not None for p in o["payments"]), sum(b["claim"] is not None for b in o["bills"]))


def _hand_paid(n, rest, one=None):
    """n claims owing $50, all of one day and provider, each with a $20 payment a person linked, and n payments of rest not
    linked, through oop.annotate: how many claims still have something left to pay. one: all linked to a single claim owing that."""
    from server import costplan
    oop.marks = lambda db, pid: {f"h{j}": {"claim": "k0" if one else f"k{j}"} for j in range(n)}
    costplan.plans = costplan.bills = lambda db, pid: []
    events = [{"id": j, "k": "claim", "d": "2025-01-01", "t": "x", "key": f"k{j}"} for j in range(n)]
    costs = [{"id": j, "d": "2025-01-01", "owe": one or 50.0, "billed": 50.0, "prov": CLINIC, "status": "Paid"} for j in range(1 if one else n)]
    pays = [{"d": "2025-01-01", "amount": a, "payee": CLINIC, "key": f"{k}{j}"} for k, a in (("h", 20.0), ("p", rest)) for j in range(n)]
    data = {"events": events, "costs": costs, "outOfPocket": {"payments": pays}, "imports": {}}
    return sum(c["counted"] > 0 for c in oop.annotate(None, 1, data, [1] * len(pays))["oop"]["claims"])


def _long_payees():
    """40 payments to a payee of 30,000 words and 184 claims to another, one a day, through oop.annotate: how many
    payments were matched to a claim."""
    from datetime import date, timedelta
    from server import costplan
    oop.marks, costplan.plans, costplan.bills = (lambda db, pid: {}), (lambda db, pid: []), (lambda db, pid: [])
    day = lambda k: (date(2025, 1, 1) + timedelta(days=k)).isoformat()   # noqa: E731
    long = " ".join(f"w{j:06d}" for j in range(30000))
    events = [{"id": j, "k": "claim", "d": day(j), "t": "x", "key": f"k{j}"} for j in range(184)]
    costs = [{"id": j, "d": day(j), "owe": 50.0, "billed": 50.0, "prov": "Other", "status": "Paid"} for j in range(184)]
    pays = [{"d": day(183), "amount": 50.0, "payee": long, "key": f"p{j}"} for j in range(40)]
    data = {"events": events, "costs": costs, "outOfPocket": {"payments": pays}, "imports": {}}
    return sum(p["claim"] is not None for p in oop.annotate(None, 1, data, [1] * 40)["oop"]["payments"])


class Crowded(unittest.TestCase):
    """Matching runs on every read of the profile, and each way of it looked at every pair: payments with claims (3,000
    and 3,000 of one day: 9 s), bills with claims (2,000 and 5,000: 23 s, more ran out of memory), payments with bills
    (20,000 and 2,000: out of memory) and payments with each other (3,000 each sent by its own export: 9 s). Each is
    timed in a child under a limit of its processor time (tests/bounded.py), at twice those counts, where looking at
    every pair would take minutes."""

    def run_bounded(self, *args, **kw):
        from tests import bounded
        r = bounded.run(_crowd, *args, cpu_seconds=3, seconds=120, memory_mb=1500, **kw)
        self.assertTrue(r.ok, r)
        return r.value

    def test_payments_and_claims(self):
        self.assertEqual(self.run_bounded(6000, 6000, 0), (0, 6000, 0, 0), "each payment one claim's")

    def test_bills_and_claims(self):
        self.assertEqual(self.run_bounded(0, 10000, 4000), (0, 0, 0, 4000), "each bill one claim's")

    def test_payments_that_add_up_to_no_claim(self):
        self.assertEqual(self.run_bounded(6000, 6000, 0, "short"), (0, 0, 0, 0), "$7 payments never add up to $50")

    def test_names_that_say_only_the_kind_of_place(self):
        self.assertEqual(self.run_bounded(6000, 6000, 1000, "kind"), (0, 6000, 0, 1000))

    def test_payments_and_bills(self):
        self.assertEqual(self.run_bounded(40000, 0, 4000), (0, 0, 8000, 0), "two $50 payments for each $100 bill")

    def test_payments_sent_again(self):
        for came in ("via", "own"):
            dup, *_ = self.run_bounded(6000, 0, 0, came)
            # (5,999 when every pair was looked at; each looks at the next oop.MAX_SAME of its amount now)
            self.assertGreater(dup, 5800, "the same payment from other imports or exports is folded in")

    def test_shares_paid_in_part_by_hand(self):
        # each claim a $20 payment linked to it, $30 of its $50 left, and as many $30 (or $7) payments not linked
        for rest, want in ((30.0, 0), (7.0, 6000)):
            self.assertEqual(self.run_bounded_of(_hand_paid, 6000, rest), want)
        self.assertEqual(self.run_bounded_of(_hand_paid, 6000, 30.0, 6000 * 20 + 45.0), 1, "all of them linked to one claim")

    def run_bounded_of(self, f, *args):
        from tests import bounded
        r = bounded.run(f, *args, cpu_seconds=3, seconds=120, memory_mb=1500)
        self.assertTrue(r.ok, r)
        return r.value

    def test_long_payee_names(self):
        # every word of a payee was looked up for each day a claim of its amount is on: 40 payments to a payee of
        # 30,000 words beside 184 claims, one a day, took 16 s on every read
        r = __import__("tests.bounded").bounded.run(_long_payees, cpu_seconds=3, seconds=120, memory_mb=1500)
        self.assertTrue(r.ok, r)
        self.assertEqual(r.value, 0, "no word in common: none matched")
        self.assertLessEqual(len(oop.words(" ".join(f"w{j:06d}" for j in range(30000)))), oop.MAX_WORDS)
        self.assertEqual(oop.words("Lakeside Clinic (fictional) Harbor"), {"lakeside", "harbor"})
        # a name of a few words repeated was read to its end (all 10 MB of it): only its first few KB are
        self.assertEqual(oop.words("ab " * 3_500_000 + "Lakeside"), set())

    def test_amounts_past_cents(self):
        # an amount kept as 1e307 had no number of cents a float holds (OverflowError): every read failed. Past
        # oop.MAX_MONEY it is none now (test_95); one just under it is matched as before
        from server import costplan
        oop.marks, costplan.plans, costplan.bills = (lambda db, pid: {}), (lambda db, pid: []), (lambda db, pid: [])
        for big in (1e307, oop.MAX_MONEY):
            with self.subTest(big):
                events = [{"id": j, "k": "claim", "d": "2025-01-01", "t": "x", "key": f"k{j}"} for j in range(2)]
                costs = [{"id": j, "d": "2025-01-01", "owe": owe, "billed": owe, "prov": CLINIC, "status": "Paid"}
                         for j, owe in enumerate((big, -big))]
                pays = [{"d": "2025-01-01", "amount": a, "payee": CLINIC, "key": f"p{j}"} for j, a in enumerate((big, -big, big, -big))]
                data = {"events": events, "costs": costs, "outOfPocket": {"payments": pays}, "imports": {}}
                o = oop.annotate(None, 1, data, [1, 1, 2, 2])["oop"]
                got = [p["claim"] for p in o["payments"]] if big > oop.MAX_MONEY else [(p["claim"], p["dup"]) for p in o["payments"]]
                self.assertEqual(got, [None] * 4 if big > oop.MAX_MONEY else [(0, None), (None, None), (None, 0), (None, 1)],
                                 "past it: no claim; under it, the first matched to the claim of it, those from the other "
                                 "import the same payments")


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
class ActivityWords(unittest.TestCase):

    def test_source_labels_alike_in_costs_oop_and_the_tax_csv(self):   # #1164
        import subprocess
        with open(os.path.join(ROOT, "www", "js", "costs.js"), encoding="utf-8") as f:
            src = f.read()
        lines = [re.search(rf"^const {n} = .*;$", src, re.M).group(0) for n in ("OOP_SRC", "oopSrc", "OOP_FILES")]
        js = ("const vm = require('vm'), ctx = vm.createContext({}); vm.runInContext(process.argv[1], ctx);"
              "console.log(JSON.stringify(vm.runInContext('[OOP_SRC, [\"manual:1\", \"payments-csv:h:1\", \"payments-firefly:h:1\", \"fhir:x\", null].map(oopSrc), [...OOP_FILES]]', ctx)))")
        r = subprocess.run(["node", "-e", js, "\n".join(lines)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        labels, srcs, files = json.loads(r.stdout)
        self.assertEqual((labels, srcs, set(files)), (oop.SRC_LABELS, ["typed", "file", "firefly", "records", "records"], set(oop.FILE_SOURCES.values())))
        self.assertEqual(taxreport.SRC, oop.SRC_LABELS)
        self.assertEqual([s for s in oop.SRC_LABELS.values() if re.search(r"\b(accounts?|banks?|export\w*)\b", s, re.I)], [], "#1163's words")

    def test_an_ofx_key_is_its_own_source(self):   # #1164, finance 4
        import subprocess
        with open(os.path.join(ROOT, "www", "js", "costs.js"), encoding="utf-8") as f:
            src = f.read()
        lines = [re.search(rf"^const {n} = .*;$", src, re.M).group(0) for n in ("OOP_SRC", "oopSrc", "OOP_FILES")]
        js = ("const vm = require('vm'), ctx = vm.createContext({}); vm.runInContext(process.argv[1], ctx);"
              "console.log(JSON.stringify(vm.runInContext('[[\"payments-ofx:h:1\", \"payments-ofx:h:1:2\"].map(oopSrc), OOP_FILES.has(\"ofx\"), OOP_SRC.ofx]', ctx)))")
        r = subprocess.run(["node", "-e", js, "\n".join(lines)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [["ofx", "ofx"], True, "From an OFX or QFX file you uploaded"])

    def test_a_qif_key_is_its_own_source(self):   # #1164, finance 5
        import subprocess
        with open(os.path.join(ROOT, "www", "js", "costs.js"), encoding="utf-8") as f:
            src = f.read()
        lines = [re.search(rf"^const {n} = .*;$", src, re.M).group(0) for n in ("OOP_SRC", "oopSrc", "OOP_FILES")]
        js = ("const vm = require('vm'), ctx = vm.createContext({}); vm.runInContext(process.argv[1], ctx);"
              "console.log(JSON.stringify(vm.runInContext('[[\"payments-qif:h:1\", \"payments-qif:h:1:2\"].map(oopSrc), OOP_FILES.has(\"qif\"), OOP_SRC.qif]', ctx)))")
        r = subprocess.run(["node", "-e", js, "\n".join(lines)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [["qif", "qif"], True, "From a QIF file you uploaded"])

    def test_a_same_mark_in_the_log(self):   # #1193
        """The activity log says what a person decided about a payment: the same payment as another (same: true),
        one of its own (false), or worked out again (null, "auto")."""
        import subprocess
        js = ("const vm = require('vm'), fs = require('fs'), ctx = vm.createContext({});"
              "vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);"
              "console.log(JSON.stringify(vm.runInContext("
              "'[true, false, null].map(same => WHAT.edit({action: \"cost\", of: \"payment\", same}))', ctx)))")
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "activity.js")], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["marked an out-of-pocket payment as the same payment as another",
                                                "marked an out-of-pocket payment as a payment of its own",
                                                "marked an out-of-pocket payment to be checked for duplicates again"])

    def test_a_payments_files_choice_and_its_wait_in_the_log(self):   # #1164
        import subprocess
        js = ("const vm = require('vm'), fs = require('fs'), ctx = vm.createContext({});"
              "vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);"
              "console.log(JSON.stringify(vm.runInContext("
              "'[WHAT.import({action: \"choose\", importer: \"payments-firefly\", read: 9, kept: 4}), WHAT.discard({waited: 7}), WHAT.discard({})]', ctx)))")
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "activity.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["read a payments file again with a choice of what counts as care, keeping 4 of 9",
                                                "discarded an import left waiting 7 days, with its file",
                                                "cancelled an import at its preview"])


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
class Page(unittest.TestCase):
    """costs.js by itself in Node: what it says for these figures. Dollars whole, dates as YYYY-MM-DD."""
    STUBS = """var said = null, tabHead = (h, ...l) => { said = [h, ...l]; }, state = {preset: "all"}, summaryState = {year: null}, costState = {},
      usd = v => "$" + Math.round(v), usd2 = v => "$" + v.toFixed(2), dayTs = d => Date.parse(d), fmtD = t => new Date(t).toISOString().slice(0, 10), isoDay = fmtD,
      capFirst = s => s[0].toUpperCase() + s.slice(1), periodLabel = s => s, inPeriod = x => x, listOf = x => x.join(" and "), DAY = 864e5,
      document = {documentElement: {}, querySelectorAll: () => []}, ResizeObserver = class { observe() {} unobserve() {} };"""

    def run_js(self, data, expr):
        import subprocess
        js = ("const vm = require('vm'), fs = require('fs'), [src, stubs, data, expr] = process.argv.slice(1), ctx = vm.createContext({});"
              "vm.runInContext(stubs + 'var DATA = ' + data, ctx); vm.runInContext(fs.readFileSync(src, 'utf8'), ctx);"
              "console.log(JSON.stringify(vm.runInContext(expr, ctx) ?? null));")
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "costs.js"), self.STUBS, json.dumps(data), expr],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    YEAR = {"start": "2026-01-01", "end": "2026-12-31", "plan": None, "paid": 0, "notPaid": 0}

    def summary(self, bills, **year):
        return self.run_js({"oop": {"years": [{**self.YEAR, **year}], "bills": bills}}, "(costHero('summary'), said[0])")

    def test_the_claims_offered_for_a_bill_and_a_payment(self):
        """Of many claims, a bill's form offers those around the date of service typed, and always the one chosen before,
        so a Save with nothing changed never moves the bill to another claim; a payment's the same."""
        costs = [{"id": n, "d": f"{2015 + n // 12}-{n % 12 + 1:02d}-10", "prov": "Pine Clinic (fictional)", "billed": 50, "owe": 10} for n in range(1, 101)]
        data = {"costs": costs, "oop": {"claims": [{"id": c["id"]} for c in costs]}}
        dom = """(() => { const node = (tag, a, ...kids) => { const x = {tag, a: a || {}, on: {}, dataset: {}, kids: kids.flat().filter(Boolean), append(...k) { x.kids.push(...k.flat().filter(Boolean)); },
              replaceChildren(...k) { x.kids = k; }, addEventListener(e, f) { x.on[e] = f; }, all() { return x.kids.flatMap(k => k.all ? [k, ...k.all()] : []); },
              querySelector(s) { return x.all().find(k => "#" + k.a.id === s) || null; }, get value() { return (x.kids.find(k => k.a.selected) || x.kids[0]).a.value; }}; return x; };
            el = node; byId = new Map(DATA.costs.map(c => [c.id, c])); canEdit = () => true; claimHow = () => ""; })()"""
        ids = "(s => [s.value, s.kids.slice(2).map(o => +o.a.value)])"
        now, typed, kept = self.run_js(data, f"""({dom}, (() => {{ const f = billForm({{id: 1, service: "2023-04-12", claim: 1, match: "marked"}}), s = f.querySelector("#bill-claim"), a = {ids}(s);
            const g = billForm(null), t = g.querySelector("#bill-claim"); g.querySelector("#bill-service").on.change({{target: {{value: "2015-06-01"}}}});
            f.querySelector("#bill-service").on.change({{target: {{value: "2021-06-01"}}}}); return [a, {ids}(t), {ids}(s)]; }})())""")
        self.assertEqual((now[0], len(now[1]), now[1][-1]), ("1", 41, 1), "the claim chosen, far from the bill, still chosen")
        self.assertEqual((typed[0], set(range(1, 11)) <= set(typed[1]), len(typed[1])), ("-1", True, 40))
        self.assertEqual((kept[0], 77 in kept[1], len(kept[1])), ("1", True, 41), "another date typed: the one chosen stays")
        near = self.run_js(data, "claimsNear(DATA.costs, '2023-04-12', '3').map(c => c.id)")
        self.assertEqual((len(near), near[-1]), (41, 3))

    def test_a_rejected_claim_reads_as_denied(self):
        """Denied on Costs is what the importers mark denied: rejected and not covered too."""
        from server.importers import claims_csv
        from tests.pagejs import page_js
        said = ["Denied", "PROVIDER_DENIED", "Rejected", "Not covered", "NOT_COVERED", "Paid", "Processed", "", None]
        got = page_js(f"{json.dumps(said)}.map(s => isDenied({{status: s}}))", ["util-app.js", "costs.js"],
                      self.STUBS + "document.querySelector = () => null; var el = () => ({});")
        self.assertEqual(got, [bool(claims_csv._DENIED.search((s or "").replace("_", " "))) for s in said])

    def test_a_calendar_year_a_plan_year_cuts_short_says_its_days(self):
        """With plan years from July, what's left of a calendar year is named by its own days, not as the whole year, and a
        year is compared only with one as long that shares no day with it."""
        def y(start, end, plan=None):
            return {**self.YEAR, "start": start, "end": end, "plan": plan}
        plans = [{"id": 1, "start": "2025-07-01", "end": "2026-06-30"}, {"id": 2, "start": "2026-07-01", "end": "2027-06-30"}]
        ys = [y("2026-07-01", "2027-06-30", 2), y("2025-07-01", "2026-06-30", 1), y("2025-01-01", "2025-12-31"), y("2024-01-01", "2024-12-31"), y("2023-01-01", "2023-12-31")]
        data = {"oop": {"plans": plans, "years": ys}}
        names, alike = self.run_js(data, "(ys => [ys.map(yearName), ys.slice(1).map((y, i) => yearsAlike(ys[i], y))])(DATA.oop.years)")
        self.assertEqual(names[1:4], ["Plan year 2025-07-01 to 2026-06-30", "2025-01-01 to 2025-06-30, outside the plan years", "2024, calendar year"])
        self.assertEqual(alike, [True, False, False, True])
        self.assertEqual(self.run_js(data, "(summaryState.year = '2025-01-01', costHero('summary'), said[0])"),
                         "No payment for care is recorded from 2025-01-01 to 2025-06-30; nothing is recorded as not yet paid.")
        one = {"oop": {"plans": [{"id": 1, "start": "2025-01-01", "end": "2025-12-31"}, {"id": 2, "start": "2027-03-01", "end": "2028-02-29"}]}}
        self.assertEqual(self.run_js(one, "[yearLeft({start: '2027-01-01', end: '2027-12-31'}), yearLeft({start: '2028-01-01', end: '2028-12-31'}), "
                                          "yearsAlike({start: '2026-01-01', end: '2026-12-31', plan: null}, {start: '2025-01-01', end: '2025-12-31', plan: 1})]"),
                         [[["2027-01-01", "2027-02-28"]], [["2028-03-01", "2028-12-31"]], True])

    def test_a_few_cents_to_go_and_refunds_above_payments_are_said(self):
        """A limit 40 cents away isn't reached, and money paid back beyond what was paid isn't "no payment recorded"."""
        self.assertEqual(self.run_js({}, "[[3000, 3000], [2999.6, 3000], [2900, 3000], [3000.2, 3000], [0, 0]].map(([g, o]) => toGo(g, o))"),
                         ["Reached", "$0.40 to go", "$100 to go", "Reached", "Reached"])
        self.assertEqual(self.run_js({}, "[[2999.6, 3000], [2900, 3000], [3000, 3000]].map(([g, o]) => gotOf(g, o))"),
                         ["$2999.60 of $3000", "$2900 of $3000", "$3000 of $3000"])   # (usd here writes no commas)
        def data(*amounts):
            return {"outOfPocket": {"payments": [{"d": "2026-04-01", "payee": "Pine Clinic", "amount": a} for a in amounts]},
                    "oop": {"payments": [{"i": i, "src": "typed"} for i in range(len(amounts))], "years": [{**self.YEAR, "paid": sum(amounts)}]}}
        for amounts, said in (((40, -160), "Refunds came to $120 more than what you paid for care"), ((40, -40), "You paid $0 for care"),
                              ((0.4,), "You paid $0.40 for care"), ((-0.4,), "Refunds came to $0.40 more than what you paid for care"), ((40,), "You paid $40 for care")):
            self.assertEqual(self.run_js(data(*amounts), "(costHero('paid'), said[0])"), said + "; nothing is recorded as not yet paid.")
            self.assertEqual(self.run_js(data(*amounts), "(costHero('summary'), said[0])"), said + " in 2026; nothing is recorded as not yet paid.")

    def test_one_claim_is_a_claim(self):
        self.assertEqual(self.run_js({}, "[0, 1, 2, '1,002'].map(n => claimsWord(n)).concat(claimsWord(1, 'pharmacy '))"),
                         ["0 claims", "1 claim", "2 claims", "1,002 claims", "1 pharmacy claim"])

    def test_how_many_claims_dont_say_the_deductible(self):
        from tests.pagejs import DOM_PAGE, page_js
        got = page_js("""[1, 2].map(n => planCard({start: "2026-01-01", end: "2026-12-31", plan: null, share: 5, towardDeductible: 3, noSplit: n, claims: [1, 2, 3]}).textContent
              .match(/\\d of 3 claims.*?deductible\\./)?.[0])""", ["util.js", "dates.js", "util-app.js", "costs.js"],
                      DOM_PAGE + "var DATA = {costs: []}, usd = v => '$' + v, canEdit = () => false, explainTermsButton = () => null;")
        self.assertEqual(got, ["1 of 3 claims doesn't say how much went to the deductible.", "2 of 3 claims don't say how much went to the deductible."])

    def test_the_bills_file_has_the_apps_own_button(self):
        """The bill form's file: the button other forms have, named by what it's for, and the file chosen said beside it."""
        from tests.pagejs import DOM_PAGE, page_js
        got = page_js("""(() => { const f = billForm(null); document.body.append(f); const x = f.querySelector("#bill-file"), names = () => f.querySelector(".bill-file-name").textContent;
            const by = x.getAttribute("aria-labelledby").split(" ").map(i => document.getElementById(i).textContent), before = names();
            x.files = [{name: "bill.pdf"}]; fire(x, "change"); const chosen = names(); x.files = []; fire(x, "change");
            return [x.type, x.closest("label").className, by, before, chosen, names()]; })()""", ["util.js", "dates.js", "util-app.js", "costs.js"],
                      DOM_PAGE + "var DATA = {costs: []}, PROFILE = {id: 1}, state = {}, costState = {}, summaryState = {}, usd2 = v => '$' + v, byId = new Map(), canEdit = () => true;")
        self.assertEqual(got, ["file", "btn pick", ["The bill's file (optional)", "Choose a file…"], "", "bill.pdf", ""])

    def test_payments_and_bills_says_paid_and_unpaid_apart(self):
        """Its headline says what was paid, and what isn't yet, as the Summary's does: a denied claim's share nobody has paid
        is in no figure of what was paid, nor its tag in what an HSA paid."""
        costs = [{"id": 9, "d": "2026-03-02", "owe": 1840, "prov": "Lakeside Imaging (fictional)", "status": "Denied"}]
        data = {"costs": costs, "outOfPocket": {"payments": [{"d": "2026-04-01", "payee": "Pine Clinic", "amount": 100}, {"d": "2026-04-02", "payee": "Plan", "amount": 186}]},
                "oop": {"payments": [{"i": 0, "src": "typed", "hsa": "HSA"}, {"i": 1, "src": "typed", "premium": True}],
                        "claims": [{"id": 9, "owe": 1840, "counted": 1840, "hsa": "HSA"}]}}
        say = lambda d: self.run_js(d, "(costHero('paid'), said)")   # noqa: E731
        self.assertEqual(say(data), ["You paid $100 for care, $100 of it from an HSA; $1840 is not yet paid.", "All claims on file · premiums not included"])
        data["oop"]["claims"][0]["counted"] = 0
        self.assertEqual(say(data)[0], "You paid $100 for care, $100 of it from an HSA; nothing is recorded as not yet paid.")

    def test_what_isnt_beyond_a_share_and_what_isnt_paid_of_a_tag(self):
        """A bill that is the full charge, or for other claims' shares too, says nothing beyond them; a denied claim's is said on
        Payments and bills with nothing else there; a tag's figure says what of it isn't paid, and the tile the parts matched."""
        b = {"id": 1, "claim": 7, "service": "2026-03-02", "amount": 1000, "owe": 250, "paid": 0}
        for bill, want in (({**b, "charge": True}, 0), ({**b, "others": 700}, 50), ({**b, "others": 800}, 0), (b, 750)):
            self.assertEqual(self.run_js({"oop": {"bills": [bill]}}, "billsBeyond(() => true)"), want)
        self.assertEqual(self.run_js({"costs": [{"id": 7, "d": "2026-03-02"}], "oop": {"claims": [], "bills": [{**b, "owe": 0, "amount": 500}]}}, "(costHero('paid'), said[0])"),
                         "No payment for care is recorded; bills ask $500 more than their claims' shares.")
        data = {"costs": [{"id": 7, "d": "2026-03-02"}, {"id": 8, "d": "2025-03-02"}], "oop": {
            "claims": [{"id": 7, "hsa": "FSA", "counted": 90, "by": []}, {"id": 8, "hsa": None, "counted": 0, "by": [0, 1]}],
            "payments": [{"i": 0, "match": "auto"}, {"i": 1, "match": "auto"}]}}
        self.assertEqual(self.run_js(data, "['HSA', 'FSA'].map(t => tagUnpaid(t, () => true)).concat(partsIn(d => d < '2026'), partsIn(d => d > '2026'), unpaidSub(0, 2))"),
                         ["", "; $90 of it not yet paid", 2, 0, "claim shares and bills with no payment recorded; 2 payments matched as parts"])
        data["oop"]["payments"][0]["match"] = "marked"
        self.assertEqual(self.run_js(data, "partsIn(() => true)"), 0, "one by hand and one more aren't parts Sanguity put together")

    def test_a_share_paid_in_part_says_what_is_paid_and_left(self):
        """The claim's row, its editor's words, the figure's line and the list's sum, from what oop.py serves."""
        claim = {"id": 7, "owe": 250, "counted": 150, "back": 0, "by": [0], "paid": 100}
        data = {"costs": [{"id": 7, "d": "2026-03-02", "owe": 250, "prov": "Pine Clinic", "ins": "Example Health"}],
                "outOfPocket": {"payments": [{"d": "2026-04-01", "payee": "Pine Clinic", "amount": 100}]},
                "oop": {"payments": [{"i": 0, "src": "typed", "claim": 7, "match": "marked"}], "claims": [claim]}}
        row = "(r => [r.amount, r.paid, r.back, srcText(r)])(oopRows().find(r => r.type === 'claim'))"
        self.assertEqual(self.run_js(data, row), [150, 100, 0, "Your share, per Example Health's claim; $100.00 paid, $150.00 left"])
        self.assertEqual(self.run_js(data, "[oopOf(oopRows()).total, oopOf(oopRows()).shares, partPaid(() => true), unpaidSub(0, 0, true)]"),
                         [250, 150, True, "claim shares and bills with no payment recorded, and what's left of shares paid in part"])
        how = "claimHow({claim: DATA.costs[0], amount: 250})"
        for hand, paid, want in ((1, 290, "matched by amount, date and provider, beside 1 payment linked by hand"), (1, 250, "with 1 other payment to that provider that add up to it")):
            by = {**data, "oop": {"claims": [{**claim, "by": [0, 1], "paid": paid}], "payments": [{"i": 0, "match": "marked"}, {"i": 1, "match": "auto"}]}}
            self.assertEqual(self.run_js(by, how), want)
        claim.update(counted=120, back=30)
        self.assertEqual(self.run_js(data, row)[3], "Your share, per Example Health's claim; $100.00 paid, $120.00 left, less $30.00 the insurer took back")
        claim.update(counted=220, by=[], paid=0)
        self.assertEqual(self.run_js(data, f"[{row}[3], partPaid(() => true)]"), ["Your share, per Example Health's claim; no payment recorded, less $30.00 the insurer took back", False])

    def test_a_bill_beyond_its_claims_share_is_said(self):
        """A denied claim's bill, or one for more than the plan says is owed, isn't in Not yet paid: said beside it, so the
        headline never says nothing is owed; one paid in full, or in another year, isn't."""
        def bill(amount, owe, paid=0, service="2026-03-02"):
            return {"id": 1, "claim": 7, "service": service, "amount": amount, "owe": owe, "paid": paid}
        self.assertEqual(self.summary([bill(500, 0)]), "No payment for care is recorded in 2026; bills ask $500 more than their claims' shares.")
        self.assertEqual(self.summary([bill(300, 200)], notPaid=200, paid=50),
                         "You paid $50 for care in 2026; $200 is not yet paid, and bills ask $100 more than their claims' shares.")
        for b in ([], [bill(500, 0, paid=500)], [bill(500, 0, service="2025-03-02")], [bill(200, 200)]):
            self.assertEqual(self.summary(b), "No payment for care is recorded in 2026; nothing is recorded as not yet paid.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
