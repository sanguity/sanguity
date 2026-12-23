#!/usr/bin/env python3
"""Plan years and bills on the Costs tab (server/costplan.py, routes_costs.py): the deductible and out-of-pocket sums
per plan year typed in, at its boundaries, with family amounts, and per calendar year outside them; plan years that
overlap or don't add up refused (#1127). A provider's bill lined up against the matching claim's share, worked out
(provider, date of service, amount) or chosen, with the payments matched to that claim and its file; a claim imported
later offered (#1128). Roles, the activity log, encryption at rest, and the export's "costPlans" and "costBills".
Fictional data only.

  python3 tests/test_costplan.py
"""
import json, os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-costplan-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, costplan, crypto, db as dbm, export, main, pdfdoc, records   # noqa: E402
from tests.whole_records import whole   # noqa: E402
import logging   # noqa: E402
from datetime import date   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
_doc = pdfdoc.Document(title="A fictional bill")   # a real one-page PDF: a file attached is checked as a document's is
_doc.page().text(50, 740, "A fictional bill", size=12)
BILL_PDF = _doc.output()
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites"}
CLINIC = "Lakeside Clinic (fictional)"


def claim(eid, t, owe, ded=None, title="Office visit"):
    c = {"id": eid, "d": t, "ins": "Example Health (fictional)", "billed": 400.0, "paid": 200.0, "owe": owe,
         "status": "Paid", "kind": "medical", "cat": "Doctor visits", "prov": CLINIC, "title": title}
    if ded is not None:
        c["ded"] = ded
    return ({"id": eid, "t": t + "T12:00:00", "k": "claim", "title": title, "sub": CLINIC, "key": f"fict:CL-{eid}"}, c)


CLAIMS = [claim(10, "2025-06-30", 90.0, 90.0),     # the day before the plan year: 2025, a calendar year
          claim(11, "2025-07-01", 120.0, 100.0),   # its first day
          claim(12, "2026-01-15", 55.0),           # no deductible part: out of pocket only
          claim(13, "2026-03-01", -20.0, -20.0, "Adjustment"),   # an adjustment counts as it is
          claim(14, "2026-06-30", 300.0, 250.0),   # its last day
          claim(15, "2026-07-01", 40.0, 0.0)]      # the next one's first day
BUILT = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional", "events": [e for e, _ in CLAIMS], "details": {},
         "labs": [], "costs": [c for _, c in CLAIMS], "upcoming": [], "problems": [], "milestones": [],
         "outOfPocket": {"payments": [   # paid the claim of 2025-07-01 (oop.py matches it)
             {"d": "2025-07-20", "payee": "Lakeside Clinic", "group": "Medical bills", "amount": 120.0, "account": "Visa", "memo": "", "est": False},
             # (#1163) a premium, paid with an HSA card, and a payment for care that pays no claim
             {"d": "2026-02-03", "payee": "Example Health (fictional)", "group": "Health insurance premiums", "amount": 186.0, "account": "HSA card", "memo": "", "est": False},
             {"d": "2026-02-10", "payee": "Corner Pharmacy (fictional)", "group": "Pharmacy", "amount": 15.0, "account": "", "memo": "", "est": False}]}}


def client():
    return TestClient(main.app, base_url="http://testserver")


class PlanYears(unittest.TestCase):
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

    def years(self):
        d = whole(self.robin, self.pid)
        ids = {e["key"]: e["id"] for e in d["events"]}
        return d["oop"], {y["start"]: y for y in d["oop"]["years"]}, ids

    def send(self, method, path, body=None, status=200, c=None):
        r = (c or self.robin).request(method, f"/api/profiles/{self.pid}/costs/{path}", json=body, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_1_calendar_years_with_none_typed(self):
        o, ys, ids = self.years()
        self.assertEqual(o["plans"], [])
        self.assertEqual(sorted(ys), ["2025-01-01", "2026-01-01"])
        y25, y26 = ys["2025-01-01"], ys["2026-01-01"]
        self.assertEqual((y25["towardDeductible"], y25["share"], y25["deductible"], y25["plan"]), (190.0, 210.0, None, None))
        # 55 with no deductible part counts toward out of pocket; the adjustment's -20 counts as it is
        self.assertEqual((y26["towardDeductible"], y26["share"], y26["noSplit"]), (230.0, 375.0, 1))
        self.assertEqual(len(y26["claims"]), 4)

    def test_1b_premiums_apart_and_one_out_of_pocket(self):
        """#1163: a year's out of pocket is the claims' shares with no payment matched plus the payments for care;
        premiums are their own figure, never in it (nor matched to a claim), and an HSA's total counts what it paid"""
        o, ys, ids = self.years()
        y25, y26 = ys["2025-01-01"], ys["2026-01-01"]
        # 2025: the 90 share unpaid, the 120 one paid by its payment (counted once, as the payment)
        self.assertEqual((y25["unpaidShares"], y25["paid"], y25["premiums"], y25["outOfPocket"], y25["notPaid"]), (90.0, 120.0, 0.0, 210.0, 90.0))
        # 2026: 55 + 300 + 40 unpaid (the -20 adjustment lists no share to pay), 15 paid for care; the 186 premium apart
        self.assertEqual((y26["unpaidShares"], y26["paid"], y26["premiums"], y26["outOfPocket"]), (395.0, 15.0, 186.0, 410.0))
        self.assertEqual((y26["hsa"], y26["fsa"], y26["insurancePaid"], y26["claimCount"]), (186.0, 0.0, 800.0, 4))
        prem = next(p for p in o["payments"] if p["premium"])
        self.assertEqual((prem["claim"], prem["hsa"], sum(p["premium"] for p in o["payments"])), (None, "HSA", 1))

    def test_2_plan_years_at_their_boundaries_and_family(self):
        self.send("POST", "plans", {"start": "2025-07-01", "deductible": 3000, "oop": 7500, "familyDeductible": 6000, "familyOop": 15000}, 201)
        o, ys, ids = self.years()
        p = o["plans"][0]
        self.assertEqual((p["start"], p["end"], p["deductible"], p["oop"], p["familyDeductible"], p["familyOop"]),
                         ("2025-07-01", "2026-06-30", 3000.0, 7500.0, 6000.0, 15000.0))
        y = ys["2025-07-01"]
        self.assertEqual(sorted(y["claims"]), sorted(ids[f"fict:CL-{n}"] for n in (11, 12, 13, 14)))   # first and last day in
        self.assertEqual((y["towardDeductible"], y["share"], y["noSplit"], y["plan"]), (330.0, 455.0, 1, p["id"]))
        self.assertEqual((y["familyDeductible"], y["familyOop"]), (6000.0, 15000.0))
        # outside it, by calendar year: the day before (2025) and the day after (2026)
        self.assertEqual((ys["2025-01-01"]["claims"], ys["2025-01-01"]["share"]), ([ids["fict:CL-10"]], 90.0))
        self.assertEqual((ys["2026-01-01"]["claims"], ys["2026-01-01"]["towardDeductible"]), ([ids["fict:CL-15"]], 0.0))
        self.assertEqual(list(ys), ["2026-01-01", "2025-07-01", "2025-01-01"], "newest first")

    def test_3_refused(self):
        for body, words in (({"start": "2026-03-01", "deductible": 1000, "oop": 5000}, "overlaps"),
                            ({"start": "2024-07-02", "deductible": 1000, "oop": 5000}, "overlaps"),   # ends 2025-07-01
                            ({"start": "2027-01-01", "deductible": -1, "oop": 5000}, "from $0"),
                            ({"start": "2027-01-01", "deductible": 2000, "oop": 1000}, "at least the deductible"),
                            ({"start": "2027-01-01", "deductible": 0, "oop": 0, "familyDeductible": 5, "familyOop": 1}, "family out-of-pocket"),
                            ({"start": "2027-02-30", "deductible": 0, "oop": 0}, "isn't a date"),
                            ({"start": "2027-01-01", "oop": 10}, "Type the deductible")):
            with self.subTest(body):
                self.assertIn(words, self.send("POST", "plans", body, 400)["detail"])
        self.send("POST", "plans", {"start": "2026-07-01", "deductible": 0, "oop": 0}, 403, c=self.kim)
        r = self.robin.post(f"/api/profiles/{self.pid}/costs/plans", json={"start": "2026-07-01", "deductible": 0, "oop": 0})
        self.assertEqual(r.status_code, 403, "the CSRF header is needed")
        self.send("PUT", "plans/99999", {"start": "2030-07-01", "deductible": 0, "oop": 0}, 404)
        # the next plan year, right after: no overlap. Changed and removed
        self.send("POST", "plans", {"start": "2026-07-01", "deductible": 1500, "oop": 4000}, 201)
        o, ys, ids = self.years()
        nxt = next(p for p in o["plans"] if p["start"] == "2026-07-01")
        self.assertEqual(ys["2026-07-01"]["claims"], [ids["fict:CL-15"]])
        self.assertNotIn("2026-01-01", ys, "every claim is in a plan year now")
        self.assertIn("overlaps", self.send("PUT", f"plans/{nxt['id']}", {"start": "2026-06-01", "deductible": 0, "oop": 0}, 400)["detail"])
        out = self.send("PUT", f"plans/{nxt['id']}", {"start": "2026-07-01", "deductible": 2000, "oop": 4000})
        self.assertEqual(next(p for p in out["oop"]["plans"] if p["id"] == nxt["id"])["deductible"], 2000.0)
        out = self.send("DELETE", f"plans/{nxt['id']}")
        self.assertEqual([p["start"] for p in out["oop"]["plans"]], ["2025-07-01"])
        db = dbm.connect()
        try:
            logged = [json.loads(crypto.dec(r[0]))
                      for r in db.execute("SELECT detail FROM activity WHERE action='edit' AND profile_id=?", (self.pid,))]
            self.assertIn({"action": "cost", "of": "plan", "change": "remove"}, logged)
            body = db.execute("SELECT body FROM cost_plans WHERE profile_id=?", (self.pid,)).fetchone()[0]
            self.assertNotIn("2025-07-01", body, "encrypted at rest")
        finally:
            db.close()

    def test_3b_a_plan_year_saved_since_isnt_overwritten(self):
        """A plan year is listed with its version; a change sent with the one its page read is refused once someone else saved
        it (409, in a sentence), changing nothing; with the one it has now it saves."""
        body = {"start": "2031-01-01", "deductible": 1000, "oop": 5000}
        mine = lambda out: next(p for p in out["oop"]["plans"] if p["start"] == "2031-01-01")   # noqa: E731
        p = mine(self.send("POST", "plans", body, 201))
        try:
            now = mine(self.send("PUT", f"plans/{p['id']}", {**body, "oop": 9000, "familyOop": 12000, "was": p["rev"]}))
            self.assertNotEqual(now["rev"], p["rev"])
            got = self.send("PUT", f"plans/{p['id']}", {**body, "deductible": 1500, "was": p["rev"]}, 409)
            self.assertTrue(got["detail"].startswith("Someone changed this since you opened it: "), got)
            self.assertEqual(next(x for x in self.years()[0]["plans"] if x["id"] == p["id"]), now, "unchanged")
            now = mine(self.send("PUT", f"plans/{p['id']}", {**body, "deductible": 1500, "oop": 9000, "was": now["rev"]}))
            self.assertEqual((now["deductible"], now["oop"]), (1500.0, 9000.0))
        finally:
            self.send("DELETE", f"plans/{p['id']}")

    def test_4_in_the_export(self):
        db = dbm.connect()
        try:
            raw = records.assemble(db, self.pid, raw=True)
            self.assertEqual([p["start"] for p in raw["costPlans"]], ["2025-07-01"])
            got = export.check_parts({"costPlans": raw["costPlans"]})
            self.assertEqual([b for _, b in got["costPlans"]],
                             [{"start": "2025-07-01", "deductible": 3000.0, "oop": 7500.0, "familyDeductible": 6000.0, "familyOop": 15000.0}])
            with self.assertRaises(ValueError):
                export.check_parts({"costPlans": [{"start": "2025-07-01", "deductible": 10, "oop": 5}]})
            # loaded back: the same plan year is here already, so it's left
            with dbm.transaction(db):
                self.assertEqual(costplan._restore(db, "cost_plans", self.pid, got["costPlans"], export._who), (0, 1))
        finally:
            db.close()

    # ---------------------------------------------------------------- bills (#1128)

    def bills(self, out=None):
        o = (out.get("records") or out)["oop"] if out else whole(self.robin, self.pid)["oop"]   # with a file: the records
        return {b["id"]: b for b in o["bills"]}

    def newest(self, out):
        return max(self.bills(out).values(), key=lambda b: b["id"])

    def test_5_bills_lined_up(self):
        o, ys, ids = self.years()
        # billed 400 two days after the claim of 2025-06-30 and one after 2025-07-01, both billed 400: the nearer
        out = self.send("POST", "bills", {"service": "2025-07-02", "provider": "Lakeside Clinic", "amount": 400, "due": "2025-08-01"}, 201)
        b1 = self.newest(out)
        pay = next(p["i"] for p in out["oop"]["payments"])
        self.assertEqual((b1["claim"], b1["match"], b1["owe"], b1["paid"], b1["payments"], b1["due"]),
                         (ids["fict:CL-11"], "auto", 120.0, 120.0, [pay], "2025-08-01"))
        # its share's amount first: 300 on the claim of 2026-06-30
        b2 = self.newest(self.send("POST", "bills", {"service": "2026-06-29", "provider": "LAKESIDE CLINIC", "amount": 300}, 201))
        self.assertEqual((b2["claim"], b2["owe"], b2["paid"]), (ids["fict:CL-14"], 300.0, 0.0))
        # another provider: no claim yet
        b3 = self.newest(self.send("POST", "bills", {"service": "2026-06-30", "provider": "Harbor Imaging", "amount": 80}, 201))
        self.assertEqual((b3["claim"], b3["match"], b3["none"]), (None, None, False))
        # chosen by hand, and "no claim yet"
        bs = self.bills(self.send("PUT", f"bills/{b3['id']}", {"service": "2026-06-30", "provider": "Harbor Imaging", "amount": 80, "claim": ids["fict:CL-12"],
                                                              "was": self.bills()[b3["id"]]["rev"]}))
        self.assertEqual((bs[b3["id"]]["claim"], bs[b3["id"]]["match"], bs[b3["id"]]["owe"]), (ids["fict:CL-12"], "marked", 55.0))
        bs = self.bills(self.send("PUT", f"bills/{b2['id']}", {"service": "2026-06-29", "provider": "Lakeside Clinic", "amount": 300, "claim": 0,
                                                              "was": bs[b2["id"]]["rev"]}))
        self.assertEqual((bs[b2["id"]]["claim"], bs[b2["id"]]["none"]), (None, True))
        bs = self.bills(self.send("PUT", f"bills/{b2['id']}", {"service": "2026-06-29", "provider": "Lakeside Clinic", "amount": 300, "claim": -1,
                                                              "was": bs[b2["id"]]["rev"]}))
        self.assertEqual(bs[b2["id"]]["claim"], ids["fict:CL-14"], "worked out again")
        for body, words in (({"service": "2026-01-01", "provider": " ", "amount": 5}, "who the bill is from"),
                            ({"service": "2026-01-01", "provider": "X", "amount": -5}, "from $0"),
                            ({"service": "2026-13-01", "provider": "X", "amount": 5}, "isn't a date"),
                            ({"service": "2026-01-01", "provider": "X", "amount": 5, "due": "soon"}, "due date"),
                            ({"service": "2026-01-01", "provider": "X", "amount": 5, "claim": 99999}, "claims"),
                            ({"service": "2026-01-01", "provider": "X", "amount": 5, "file_import": 99999}, "file")):
            with self.subTest(body):
                self.assertIn(words, self.send("POST", "bills", body, 400)["detail"])
        self.send("POST", "bills", {"service": "2026-01-01", "provider": "X", "amount": 5}, 403, c=self.kim)
        self.send("DELETE", "bills/99999", status=404)
        self.send("DELETE", f"bills/{b3['id']}")
        self.assertNotIn(b3["id"], self.bills())

    def test_6_a_file_and_a_later_claim(self):
        up = self.robin.post(f"/api/profiles/{self.pid}/uploads", headers=H).json()["id"]
        self.robin.put(f"/api/profiles/{self.pid}/uploads/{up}/files", params={"path": "bill.pdf"}, content=BILL_PDF, headers=H)
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/uploads/{up}/finish", headers=H).status_code, 200)
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"save": True, "keep_duplicates": True, "items": [
            {"kind": "document", "date": "2027-02-01", "title": "Bill: Harbor Imaging", "upload": str(up), "file": "bill.pdf"}]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        b = self.newest(self.send("POST", "bills", {"service": "2027-02-01", "provider": "Harbor Imaging (fictional)", "amount": 500,
                                                    "file_import": r.json()["import_id"]}, 201))
        d = whole(self.robin, self.pid)
        doc = next(e for e in d["events"] if e["id"] == b["file"])
        self.assertEqual((doc["k"], doc["title"], b["claim"]), ("document", "Bill: Harbor Imaging", None))
        self.assertEqual(self.robin.get("/" + d["details"][str(doc["id"])]["url"]).content, BILL_PDF)
        # a claim imported later is offered
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"save": True, "items": [
            {"kind": "claim", "date": "2027-02-02", "provider": "Harbor Imaging", "title": "MRI", "billed": "500", "paid": "380", "owe": "120"}]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        x = self.bills()[b["id"]]
        self.assertEqual((x["match"], x["owe"], x["file"]), ("auto", 120.0, b["file"]))
        # changed: the file kept; then dropped
        body = {"service": "2027-02-01", "provider": "Harbor Imaging", "amount": 500}
        self.assertEqual(self.bills(self.send("PUT", f"bills/{b['id']}", {**body, "was": x["rev"]}))[b["id"]]["file"], b["file"])
        self.assertIsNone(self.bills(self.send("PUT", f"bills/{b['id']}", {**body, "drop_file": True, "was": self.bills()[b["id"]]["rev"]}))[b["id"]]["file"])
        db = dbm.connect()
        try:
            self.assertNotIn("Harbor", db.execute("SELECT body FROM cost_bills WHERE id=?", (b["id"],)).fetchone()[0], "encrypted at rest")
            raw = records.assemble(db, self.pid, raw=True)
            got = export.check_parts({"costBills": raw["costBills"]})
            self.assertEqual(len(got["costBills"]), len(raw["costBills"]))
            self.assertEqual(got["costBills"][0][1]["service"], "2025-07-02")
        finally:
            db.close()

    def test_6b_a_save_from_an_older_page_is_refused(self):   # #1563
        """A bill is listed with its version (rev); a change sent with the one its page read (was) is refused (409, in a
        sentence) once someone has saved it since, as is one sent with none, and changes nothing; with the one it has
        now it saves"""
        b = self.newest(self.send("POST", "bills", {"service": "2027-03-01", "provider": "Older Page Clinic (fictional)", "amount": 90}, 201))
        try:
            old = b
            self.assertRegex(old["rev"], r"^[0-9a-f]{20}$")
            body = {"service": "2027-03-01", "provider": "Older Page Clinic (fictional)", "amount": 90}
            now = self.bills(self.send("PUT", f"bills/{b['id']}", {**body, "amount": 95, "was": old["rev"]}))[b["id"]]
            self.assertNotEqual(now["rev"], old["rev"], "another version")
            for sent in ({**body, "due": "2027-04-01", "was": old["rev"]}, {**body, "due": "2027-04-01"}):   # read before; none sent
                got = self.send("PUT", f"bills/{b['id']}", sent, 409)
                self.assertTrue(got["detail"].startswith("Someone changed this since you opened it: "), got)
                self.assertEqual(self.bills()[b["id"]], now, "the bill unchanged")
            got = self.bills(self.send("PUT", f"bills/{b['id']}", {**body, "amount": 95, "due": "2027-04-01", "was": now["rev"]}))[b["id"]]
            self.assertEqual((got["amount"], got["due"]), (95.0, "2027-04-01"))
            self.send("PUT", "bills/99999", {**body, "was": now["rev"]}, 404)
            self.send("PUT", f"bills/{b['id']}", {**body, "was": got["rev"]}, 403, c=self.kim)
        finally:   # (the later tests line up the bills there are: this one never among them)
            self.robin.delete(f"/api/profiles/{self.pid}/costs/bills/{b['id']}", headers=H)

    def test_7_a_bill_with_no_claim_paid(self):   # #1193
        """A self-pay bill (no claim will come) is Not yet paid until its payment is typed in: then it's paid, matched
        as a claim's payment is (the provider, the amount, from a few days before its date of service), and once."""
        def year(d):
            return next(y for y in self.years()[0]["years"] if y["start"] <= d <= y["end"])
        before = year("2026-08-15")
        b = self.newest(self.send("POST", "bills", {"service": "2026-08-15", "provider": "Selfpay Dental Studio (fictional)", "amount": 75}, 201))
        self.assertEqual((b["claim"], year("2026-08-15")["notPaid"]), (None, round(before["notPaid"] + 75, 2)))
        n = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"save": True, "items": [   # another provider's 75 first
            {"kind": "payment", "date": "2026-08-20", "payee": "Corner Pharmacy (fictional)", "amount": "75"}]}, headers=H).json()
        self.assertEqual(year("2026-08-15")["notPaid"], round(before["notPaid"] + 75, 2), "another payee's payment pays no bill")
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"save": True, "items": [
            {"kind": "payment", "date": "2026-08-20", "payee": "Selfpay Dental Studio", "amount": "75"}]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        o, _, _ = self.years()
        y, x = year("2026-08-15"), {b["id"]: b for b in o["bills"]}[b["id"]]
        pay = next(p for p in o["payments"] if p["bill"] == b["id"])
        self.assertEqual((y["notPaid"], y["paid"]), (before["notPaid"], round(before["paid"] + 150, 2)), "paid, so no longer not yet paid")
        self.assertEqual((x["paid"], x["payments"], x["paidBy"], pay["claim"]), (75.0, [pay["i"]], "auto", None))
        self.send("DELETE", f"bills/{b['id']}")
        for imp in (n["import_id"], r.json()["import_id"]):
            self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{imp}/undo", headers=H).status_code, 200)

    def test_8_a_bill_paid_in_parts(self):   # #1355, #1379
        """A self-pay bill paid in instalments: the payments to its provider that add up to it exactly pay it, each
        payment one bill's only; one payment short of it pays none of it (the whole bill stays not yet paid), and one
        that would go past the bill pays no bill. A payment of another amount to a payee with no word in common pays no
        bill, and isn't matched to one by hand either."""
        def year(d):
            return next(y for y in self.years()[0]["years"] if y["start"] <= d <= y["end"])

        def pay(*items):
            r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"save": True, "items": [
                {"kind": "payment", "date": d, "payee": who, "amount": str(a)} for d, who, a in items]}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()["import_id"]
        before = year("2026-11-02")
        b = self.newest(self.send("POST", "bills", {"service": "2026-11-02", "provider": "Harbor Imaging (fictional)", "amount": 300}, 201))
        b2 = self.newest(self.send("POST", "bills", {"service": "2026-11-03", "provider": "Harbor Imaging", "amount": 300}, 201))
        self.assertEqual(year("2026-11-02")["notPaid"], round(before["notPaid"] + 600, 2))
        imps = [pay(("2026-11-12", "Harbor Imaging", 150))]
        x = self.bills()[b["id"]]
        self.assertEqual((x["paid"], x["payments"], year("2026-11-02")["notPaid"]), (0.0, [], round(before["notPaid"] + 600, 2)),
                         "half a bill isn't worked out to be this bill's")
        # the second instalment on another date, then a third and a fourth: two a bill, the older bill first
        imps.append(pay(("2026-11-15", "Harbor Imaging", 150), ("2026-11-20", "Harbor Imaging", 150), ("2026-12-01", "Harbor Imaging", 150),
                        ("2026-12-02", "Harbor Imaging", 150)))
        o = self.years()[0]
        bs = {x["id"]: x for x in o["bills"]}
        by = {p["i"]: p for p in o["payments"]}
        for x in (bs[b["id"]], bs[b2["id"]]):
            self.assertEqual((x["paid"], len(x["payments"]), x["left"], x["paidBy"]), (300.0, 2, 0.0, "auto"))
        self.assertFalse(set(bs[b["id"]]["payments"]) & set(bs[b2["id"]]["payments"]), "a payment pays one bill")
        self.assertEqual(sorted(by[i]["bill"] for i in bs[b["id"]]["payments"] + bs[b2["id"]]["payments"]), sorted([b["id"]] * 2 + [b2["id"]] * 2))
        spare = [p for p in o["payments"] if p["bill"] is None and p["claim"] is None and p["key"].startswith("manual:")]
        self.assertEqual(len(spare), 1, "the fifth $150 would go past both bills: paying none")
        y = year("2026-11-02")
        self.assertEqual(y["notPaid"], before["notPaid"], "paid, so no longer not yet paid")
        self.assertEqual(y["outOfPocket"], round(y["unpaidShares"] + y["unpaidBills"] + y["paid"], 2))
        # another amount, a payee with no word in common: worked out to pay no bill, and it can't be matched by hand
        self.send("DELETE", f"bills/{b2['id']}")
        b3 = self.newest(self.send("POST", "bills", {"service": "2027-03-01", "provider": "Bayview Surgery (fictional)", "amount": 300}, 201))
        imps.append(pay(("2027-03-10", "Pay desk", 270)))
        d = whole(self.robin, self.pid)
        p270 = next(p for p in d["oop"]["payments"] if d["outOfPocket"]["payments"][p["i"]]["amount"] == 270)
        self.assertIsNone(p270["bill"])
        self.assertEqual(year("2027-03-01")["notPaid"] - year("2027-03-01")["unpaidShares"], 300.0)
        out = self.send("PUT", "mark", {"payment": p270["key"], "bill": b3["id"], "hsa": "auto"})
        self.assertEqual({b["id"]: b for b in out["oop"]["bills"]}[b3["id"]]["payments"], [])
        for bid in (b["id"], b3["id"]):
            self.send("DELETE", f"bills/{bid}")
        for imp in imps:
            self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/imports/{imp}/undo", headers=H).status_code, 200)

    def test_9_a_date_past_the_calendar(self):   # #1214, #1217
        """A plan year from 9999-06-01 answered 500 (its end, a year on, is past the calendar's last day), and a date
        typed in years like 0001 or 9999 was kept. A plan year's start, a bill's date of service and its due date are
        refused outside 1900 to 2200, in words; a plan year from late 9999 already stored still loads, ending on the
        calendar's last day."""
        for start in ("9999-06-01", "9999-12-31", "0001-01-01", "1899-12-31", "2201-01-01"):
            with self.subTest(start):
                self.assertIn("from 1900 to 2200", self.send("POST", "plans", {"start": start, "deductible": 0, "oop": 0}, 400)["detail"])
        for field in ("service", "due"):
            with self.subTest(field):
                body = {"service": "2027-03-01", "provider": CLINIC, "amount": 10, field: "9999-12-31"}
                self.assertIn("from 1900 to 2200", self.send("POST", "bills", body, 400)["detail"])
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                eid = costplan._save(db, "cost_plans", self.pid, {"id": None, "username": "robin"},
                                     {"start": "9999-06-01", "deductible": 0.0, "oop": 0.0})
        finally:
            db.close()
        d = whole(self.robin, self.pid)
        self.assertEqual([(p["start"], p["end"]) for p in d["oop"]["plans"] if p["id"] == eid], [("9999-06-01", "9999-12-31")])
        self.assertEqual(costplan.end_of(date(9999, 6, 1)), date(9999, 12, 31))
        self.send("DELETE", f"plans/{eid}")

    def test_9b_an_export_with_such_a_date_still_restores(self):   # review of batch 2 task 3
        """A plan year or bill typed before dates were held to 1900 to 2200 (a plan year from 9999-06-01, a bill's
        service mistyped 0202-03-01, due 9999-12-31) is in the person's own export: loading it is not refused whole, as
        every reader of such a date is guarded; the records load, and typing one in is still refused."""
        db = dbm.connect()
        try:
            data = {"events": [], "costPlans": [{"start": "9999-06-01", "deductible": 0, "oop": 0, "by": "robin", "at": 1764000000}],
                    "costBills": [{"service": "0202-03-01", "provider": CLINIC, "amount": 10, "due": "9999-12-31", "by": "robin", "at": 1764000001}]}
            with dbm.transaction(db):
                n = export.restore(db, self.pid, data, lambda f: None, [])
            self.assertEqual((n["costPlans"], n["costBills"]), (1, 1))
        finally:
            db.close()
        d = whole(self.robin, self.pid)
        plan = next(p for p in d["oop"]["plans"] if p["start"] == "9999-06-01")
        self.assertEqual(plan["end"], "9999-12-31")
        bill = next(b for b in d["oop"]["bills"] if b["service"] == "0202-03-01")
        self.assertIn("from 1900 to 2200", self.send("POST", "plans", {"start": "9999-06-01", "deductible": 0, "oop": 0}, 400)["detail"])
        self.send("DELETE", f"plans/{plan['id']}")
        self.send("DELETE", f"bills/{bill['id']}")

    def test_9c_an_amount_past_the_largest_number(self):   # review of batch 2 task 3
        """1e999 written out as a 400-digit integer as a plan year's or a bill's amount: costplan.amount raised
        OverflowError (math.isfinite can't convert it), so a backup's check of an export whose bill holds one failed
        with an error, not a refusal. Each is refused in words; through the API the route's model refuses it first."""
        huge = 10 ** 400
        for path, body in (("plans", {"start": "2031-01-01", "deductible": huge, "oop": 0}),
                           ("plans", {"start": "2031-01-01", "deductible": 0, "oop": huge}),
                           ("bills", {"service": "2027-03-01", "provider": CLINIC, "amount": huge})):
            with self.subTest(body):   # the route's own model refuses it (422, "a valid number") before costplan reads it
                self.assertIn("valid number", json.dumps(self.send("POST", path, body, 422)["detail"]))
        for x in (huge, -huge):
            with self.subTest(x):
                with self.assertRaises(costplan.PlanError) as e:
                    costplan.amount(x, "amount billed")
                self.assertIn("isn't an amount", str(e.exception))
        with self.assertRaises(ValueError) as e:
            export.check_parts({"costBills": [{"service": "2027-03-01", "provider": CLINIC, "amount": huge}]})
        self.assertIn("isn't an amount", str(e.exception))

    def test_9d_a_bill_or_plan_year_alone_is_records(self):   # #1236
        """A profile with nothing imported and only a bill, or only a plan year, typed in (the claims' import undone,
        say) answered 204, so the page said "no records yet" and Costs, where the bill is, wasn't drawn. Each is records
        of its own, as follow-ups and records requests are."""
        from server import profiles as prof
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        a, b = (prof.create_profile(db, f"Costs alone {n} (fictional)", owner_id=uid) for n in ("bill", "plan"))
        db.close()
        for pid, path, body in ((a, "bills", {"service": "2026-10-01", "provider": CLINIC, "amount": 120}),
                                (b, "plans", {"start": "2026-01-01", "deductible": 500, "oop": 2000})):
            with self.subTest(path):
                url = f"/api/profiles/{pid}/data"
                self.assertEqual(self.robin.get(url).status_code, 204, "nothing yet")
                r = self.robin.post(f"/api/profiles/{pid}/costs/{path}", json=body, headers=H)
                self.assertEqual(r.status_code, 201, r.text)
                got = self.robin.get(url)
                self.assertEqual(got.status_code, 200, f"a {path[:-1]} alone is records")
                self.assertEqual(len(got.json()["oop"][path]), 1)
                self.assertEqual(got.json()["events"], [])


    def test_9e_an_export_holds_the_bills_and_plan_years_a_profile_keeps(self):   # release 0.3.0 security pass
        """A profile keeps at most MAX_BILLS bills and MAX_PLANS plan years typed in; an export loaded back was let past
        both, so a hand-made one with thousands of bills made every read of the profile slow. An export with more is
        refused whole when it's read, saying why; one that would take the profile past either is refused when it's
        saved, nothing kept; up to them is loaded."""
        from server import profiles as prof
        bills = [{"service": "2026-03-01", "provider": CLINIC, "amount": 1 + j} for j in range(costplan.MAX_BILLS + 1)]
        plans = [{"start": f"{1901 + j}-01-01", "deductible": 0, "oop": 0} for j in range(costplan.MAX_PLANS + 1)]
        with self.assertRaisesRegex(ValueError, f"at most {costplan.MAX_BILLS:,} bills. Remove some bills"):
            export.check_parts({"costBills": bills})
        with self.assertRaisesRegex(ValueError, f"at most {costplan.MAX_PLANS:,} plan years. Remove some plan years"):
            export.check_parts({"costPlans": plans})
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Many bills (fictional)", owner_id=uid)
            with dbm.transaction(db):
                n = export.restore(db, pid, {"costBills": bills[:-2], "costPlans": plans[:-2]}, lambda f: None, [])
            self.assertEqual((n["costBills"], n["costPlans"]), (costplan.MAX_BILLS - 1, costplan.MAX_PLANS - 1))
            for part, rows, table, what in (("costBills", bills, "cost_bills", "bills"), ("costPlans", plans, "cost_plans", "plan years")):
                with self.subTest(part), self.assertRaisesRegex(ValueError, f"at most {len(rows) - 1:,} {what}, .* Remove some {what}"), dbm.transaction(db):
                    export.restore(db, pid, {part: rows[-2:]}, lambda f: None, [])
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table} WHERE profile_id=?", (pid,)).fetchone()[0], len(rows) - 2)
                with dbm.transaction(db):   # the one already here and one more: up to the limit
                    self.assertEqual(export.restore(db, pid, {part: rows[-3:-1]}, lambda f: None, [])[part], 1)
        finally:
            db.close()

    def test_9e2_an_exports_plan_year_that_overlaps_one_here(self):
        """Two plan years never overlap, as typing one in is refused: one an export brings that overlaps one here (its
        deductible changed since, say) is left out and counted, and the rest of the export is put back."""
        from server import profiles as prof
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Overlaps (fictional)", owner_id=uid)
            plan = lambda start, ded: {"start": start, "deductible": ded, "oop": 5000}   # noqa: E731
            with dbm.transaction(db):
                export.restore(db, pid, {"costPlans": [plan("2026-01-01", 1000)]}, lambda f: None, [])
            with dbm.transaction(db):
                n = export.restore(db, pid, {"costPlans": [plan("2026-07-01", 1500), plan("2026-01-01", 2000), plan("2026-01-01", 1000), plan("2027-01-01", 1000)]},
                                   lambda f: None, [])
            self.assertEqual((n["costPlans"], n["costPlansLeft"], n["here"]), (1, 2, 1))
            self.assertEqual([(p["start"], p["deductible"]) for p in costplan.plans(db, pid)], [("2026-01-01", 1000), ("2027-01-01", 1000)])
        finally:
            db.close()

    def test_9f_an_amount_typed_with_a_comma(self):   # release 0.3.0 app user test, finding a2
        """Add a bill, Amount billed "12,50": the page took every comma out, so it was saved as $1,250.00, 100 times
        what was typed, with no question. Money typed on Costs is read as written, by the server (common.money_text),
        the page sending what was typed: a comma before groups of three digits is in thousands ("1,250",
        "12,500.00"), one before one or two digits at the end a decimal comma ("12,50" is 12.50, "12,5" 12.50), and any
        other comma ("1,2,3", "12,5000") is refused, saying how to write it. The page's own check (ranges.js
        moneyRead, before a bill's file is sent) reads each the same."""
        from server import profiles as prof
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = prof.create_profile(db, "Comma amounts (fictional)", owner_id=uid)
        db.close()
        url = f"/api/profiles/{pid}/costs/"
        read = {"12,50": 12.5, "12,5": 12.5, "1,250": 1250, "12,500.00": 12500, "$1,250.75": 1250.75, "1250": 1250,
                "12.50": 12.5, " 3 000 ": 3000, "1,234,567.8": 1234567.8, "$ 12.50 ": 12.5, "1 250": 1250, "12 500.00": 12500}
        refused = ("1,2,3", "12,5000", "1234,500", "0,500", "1,25,000", "12,", ",50", "1.234,50", "1,250,00",
                   "12 50", "1, 250", "1 2,50", "1 250,50", "12 5000", "1 2 3", "0 500")   # a space too: "12 50" was 1250
        for typed, want in read.items():
            with self.subTest(typed):
                self.assertEqual(costplan.amount(typed, "amount billed"), want)
                r = self.robin.post(url + "bills", json={"service": "2026-10-01", "provider": CLINIC, "amount": typed}, headers=H)
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual([b["amount"] for b in r.json()["oop"]["bills"] if b["service"] == "2026-10-01"][-1:], [want])
                for b in r.json()["oop"]["bills"]:
                    self.robin.delete(url + f"bills/{b['id']}", headers=H)
        for typed in refused:
            with self.subTest(typed):
                with self.assertRaises(costplan.PlanError) as e:
                    costplan.amount(typed, "amount billed")
                self.assertIn("commas only between thousands and a point before the cents, such as 1,250.00 or 12.50", str(e.exception))
                r = self.robin.post(url + "bills", json={"service": "2026-10-01", "provider": CLINIC, "amount": typed}, headers=H)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertIn("amount billed", r.json()["detail"])
                self.assertIn("commas only between thousands", r.json()["detail"])
        for typed in ("lots", "1e3", "١٢", "-", "12.5.0"):
            with self.subTest(typed), self.assertRaisesRegex(costplan.PlanError, "isn't an amount"):
                costplan.amount(typed, "amount billed")
        r = self.robin.post(url + "plans", json={"start": "2026-01-01", "deductible": "3,000", "oop": "12,500.00", "familyDeductible": "6000,5"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual({k: r.json()["oop"]["plans"][0][k] for k in ("deductible", "oop", "familyDeductible")},
                         {"deductible": 3000, "oop": 12500, "familyDeductible": 6000.5})
        r = self.robin.post(url + "plans", json={"start": "2027-01-01", "deductible": "1,2,3", "oop": "5000"}, headers=H)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("The deductible, 1,2,3, can't be read", r.json()["detail"])
        if shutil.which("node") or os.environ.get("CI"):   # the page's check: the same reading
            import subprocess
            cases = list(read) + list(refused) + ["lots", "1e3", "-"]
            js = ("const vm = require('vm'), fs = require('fs'), ctx = vm.createContext({CFG: {units: {}}});"
                  "vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);"
                  "console.log(JSON.stringify(vm.runInContext(`${process.argv[2]}.map(t => moneyRead(t))`, ctx)));")
            out = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "ranges.js"), json.dumps(cases)],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(json.loads(out.stdout), [read[t] if t in read else "commas" if t in refused else None for t in cases])


if __name__ == "__main__":
    unittest.main(verbosity=2)
