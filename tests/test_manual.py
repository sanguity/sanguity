#!/usr/bin/env python3
"""Lab results typed in on the import page (server/routes_manual.py, issue #27): typed rows become lab results with
their ranges, flags and canonical names; the same rows typed and in an imported CSV get the same keys; rows that
can't be read are refused with their reasons and nothing is saved; viewers can't save; the save is one import,
logged with its counts. Every other kind of record (visits, stays, studies, medications and fills, problems, claims,
payments, appointments, vitals, home measurements, workouts and documents with a file) lands where the page reads its
kind; mixed kinds save as one import that undo removes whole, watch data and the document's file included; typed
records the profile has already are flagged and left out. Fictional data only.

  python3 tests/test_manual.py
"""
import os, re, struct, sys, tempfile, time, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-manual-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

import io, json, logging   # noqa: E402

import pypdf   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, crypto, db as dbm, journal_photos, main, ocr, pdfdoc, profiles as prof, records, uploads   # noqa: E402
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "ash": "copper meadow sleepy anchor"}
CSV = os.path.join(ROOT, "tests", "fixtures", "csv", "us_comma.csv")

# us_comma.csv's readable rows, typed in with ISO dates (the key is over the time read, not the text of the date)
TYPED = [
    {"date": "2025-03-14", "test": "Hemoglobin", "value": "12.9", "unit": "g/dL", "range": "13.5 - 17.5", "flag": "L"},
    {"date": "2025-03-14", "test": "Platelet Count", "value": "1,200", "unit": "K/uL", "range": "150-400"},
    {"date": "2025-03-14", "test": "LDL Cholesterol", "value": "131", "unit": "mg/dL", "range": "<100"},
    {"date": "2025-03-14", "test": "HDL Cholesterol", "value": "72", "unit": "mg/dL", "range": ">40"},
    {"date": "2025-03-14", "test": "Urine Protein", "value": "Negative", "range": "Negative"},
    {"date": "2025-04-02", "test": "Hemoglobin", "value": "13.8", "unit": "g/dL", "range": "13.5 - 17.5"},
    {"date": "2025-04-02", "test": "CRP", "value": "<5", "unit": "mg/L", "range": "<10"},
]


def client():
    return TestClient(main.app, base_url="http://testserver")


def count(pid):
    db = dbm.connect()
    try:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
                for t in ("imports", "events", "series", "results")}
    finally:
        db.close()


def keys(data):
    return ({e["key"] for e in data["events"] if e.get("key")}, {s["key"] for s in data["labs"] if s.get("key")})


class Manual(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()   # lifespan: database, key, the import worker
        db = dbm.connect()
        uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=uids["robin"])
        cls.csv_pid = prof.create_profile(db, "Robin's spreadsheet (fictional)", owner_id=uids["robin"])
        cls.typed_pid = prof.create_profile(db, "Robin typed (fictional)", owner_id=uids["robin"])
        cls.bad_pid = prof.create_profile(db, "Robin refused (fictional)", owner_id=uids["robin"])
        cls.kinds_pid, cls.mixed_pid, cls.dup_pid, cls.refuse_pid = (
            prof.create_profile(db, f"Robin {n} (fictional)", owner_id=uids["robin"]) for n in ("kinds", "mixed", "again", "items refused"))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uids["kim"], cls.pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (uids["ash"], cls.pid))
        db.close()
        cls.robin, cls.kim, cls.ash = (cls.login(n) for n in ("robin", "kim", "ash"))

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def post(self, rows, save=True, pid=None, c=None):
        return (c or self.robin).post(f"/api/profiles/{pid or self.pid}/manual", json={"rows": rows, "save": save}, headers=H)

    def data(self, pid):
        return whole(self.robin, pid)

    # ---------------------------------------------------------------- saving

    def test_typed_rows_become_lab_results(self):
        r = self.post([{"date": "2026-02-03", "time": "08:15", "test": "HGB", "value": "12.1", "unit": "g/dL",
                        "range": "13.5 - 17.5", "lab": "Northfield Lab (fictional)"},
                       {"date": "2026-02-03", "time": "08:15", "test": "glucose", "value": "104", "unit": "mg/dL",
                        "low": "70", "high": "99"},
                       {"date": "2026-02-03", "test": "Vitamin Q (fictional)", "value": "3.3", "unit": "ng/mL", "flag": "H"},
                       {}])   # an empty row is left out
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["counts"]["results"], 3)
        self.assertEqual(j["counts"]["series"], 3)
        self.assertEqual(j["range"], {"from": "2026-02-03", "to": "2026-02-03"})
        labs = {s["name"]: s for s in self.data(self.pid)["labs"]}
        hgb = labs["Hemoglobin"]   # the canonical names lab-aliases.json gives HGB and glucose
        self.assertEqual(hgb["key"], "loinc:718-7")
        self.assertEqual(hgb["pts"], [["2026-02-03T08:15:00", 12.1, 13.5, 17.5, "L", "12.1", "Typed in"]])
        self.assertEqual(labs["Glucose, Blood"]["pts"][0][1:5], [104, 70, 99, "H"])
        self.assertEqual(labs["Vitamin Q (fictional)"]["pts"][0][4], "H")   # a flag typed with no range
        self.assertEqual(labs["Vitamin Q (fictional)"]["pts"][0][0], "2026-02-03T12:00:00")   # no time: midday, as CSVs
        data = self.data(self.pid)
        day = next(e for e in data["events"] if e.get("key") == "csv:labday:2026-02-03")
        self.assertEqual((day["k"], day["title"], day["abn"]), ("lab", "3 lab results", 3))
        item = next(e for e in data["events"] if e["k"] == "labitem" and e["title"] == "HGB")
        self.assertEqual(data["details"][str(item["id"])]["lab"], "Northfield Lab (fictional)")
        self.assertEqual(sorted(data["details"][str(day["id"])]["ids"]),
                         sorted(e["id"] for e in data["events"] if e["k"] == "labitem" and e["t"].startswith("2026-02-03")))
        db = dbm.connect()
        try:
            imp = db.execute("SELECT origin, format FROM imports WHERE profile_id=? ORDER BY id DESC", (self.pid,)).fetchone()
            self.assertEqual(tuple(imp), ("manual", "manual"))
            log = activity.for_profile(db, self.pid, action="import")[0]
            self.assertEqual((log["actor"], log["detail"]["importer"], log["detail"]["counts"]["results"]), ("robin", "manual", 3))
        finally:
            db.close()
        # the history counts what was typed (#513, #517: the save's own counts): three results in three tests
        e = self.robin.get(f"/api/profiles/{self.pid}/imports").json()["imports"][0]
        self.assertEqual((e["origin"], e["counts"]["typed"], e["counts"]["series"], e["counts"]["results"]), ("manual", {"labs": 3}, 3, 3))
        # one saved before the save's counts were kept (no note): counted from its rows, the lab day and its items not
        # as events
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                db.execute("UPDATE imports SET note=NULL WHERE id=?", (e["id"],))
        finally:
            db.close()
        e = self.robin.get(f"/api/profiles/{self.pid}/imports").json()["imports"][0]
        self.assertEqual(e["counts"], {"events": 0, "kinds": {}, "series": 3, "results": 3, "documents": 0})

    def test_same_rows_as_a_csv_import_same_keys(self):
        db = dbm.connect()
        try:
            up = uploads.create(db, self.csv_pid, None)
            with open(CSV, "rb") as f:
                uploads.add_file(db, self.csv_pid, up, "labs.csv", io.BytesIO(f.read()))
            uploads.finish(db, self.csv_pid, up)
        finally:
            db.close()
        r = self.robin.post(f"/api/profiles/{self.csv_pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        jid, end = r.json()["id"], time.time() + 20
        while (j := self.robin.get(f"/api/profiles/{self.csv_pid}/jobs/{jid}").json())["state"] not in ("done", "failed"):
            self.assertLess(time.time(), end, j)
            if j["state"] == "preview":   # an import waits at its preview (#22): save it, as the page's Save does
                c = self.robin.post(f"/api/profiles/{self.csv_pid}/jobs/{jid}/confirm", json={}, headers=H)
                self.assertEqual(c.status_code, 202, c.text)
            time.sleep(0.05)
        self.assertEqual((j["state"], j["importer"]), ("done", "csv"), j)
        r = self.post(TYPED, pid=self.typed_pid)
        self.assertEqual(r.status_code, 200, r.text)
        from_csv, typed = self.data(self.csv_pid), self.data(self.typed_pid)
        self.assertEqual(keys(typed), keys(from_csv))
        self.assertEqual(len(keys(typed)[0]), 9)   # seven results and two days
        norm = lambda d: sorted((s["name"], s["key"], s["unit"], [p[:6] for p in s["pts"]], s["txt"]) for s in d["labs"])
        self.assertEqual(norm(typed), norm(from_csv))   # names, ranges and flags read alike; only the source tag differs
        self.assertEqual({p[6] for s in typed["labs"] for p in s["pts"]}, {"Typed in"})

    # ---------------------------------------------------------------- refusing

    def test_bad_rows_refused_with_reasons_and_nothing_saved(self):
        before = count(self.bad_pid)
        rows = [{"date": "2026-01-05", "test": "WBC", "value": "6.1", "unit": "K/uL"},
                {"date": "2026-01-05", "value": "4.4"},
                {"test": "WBC", "value": "5"},
                {"date": "2026-13-40", "test": "WBC", "value": "5"},
                {"date": "2026-01-06", "test": "WBC"},
                {"date": "2026-01-05", "test": "wbc", "value": "6.1", "unit": "K/uL"}]
        r = self.post(rows, pid=self.bad_pid)
        self.assertEqual(r.status_code, 400, r.text)
        j = r.json()
        self.assertEqual(j["problems"], ["Row 2 needs a test name.", "Row 3 needs a date.",
                                         "Row 4 has a date that couldn't be read (2026-13-40).", "Row 5 needs a value.",
                                         "Row 6 repeats row 1."])
        self.assertTrue(j["detail"].startswith("Row 2 needs a test name.") and j["detail"].endswith("Nothing was saved."), j["detail"])
        self.assertEqual([x["ok"] for x in j["rows"]], [True, False, False, False, False, False])
        self.assertEqual(count(self.bad_pid), before)
        r = self.post([{}, {"date": "", "test": " "}], pid=self.bad_pid)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "There's nothing to save: type a result first."))
        r = self.post([{"date": "03/04/2026", "test": "WBC", "value": "5"}], pid=self.bad_pid)   # 3 April or 4 March?
        self.assertEqual(r.status_code, 400)
        self.assertIn("YYYY-MM-DD", r.json()["problems"][0])
        r = self.post([{"date": "03/04/2026", "test": "WBC", "value": "5"},   # another row settles it: day first
                       {"date": "25/04/2026", "test": "WBC", "value": "6"}], save=False, pid=self.bad_pid)
        self.assertEqual([x["date"] for x in r.json()["rows"]], ["2026-04-03", "2026-04-25"])
        self.assertEqual(count(self.bad_pid), before)

    def test_money_typed_with_a_comma(self):   # release 0.3.0 app user test, finding a2
        """Money typed in a record (a payment's amount, a claim's or a fill's billed, paid, owe and deductible) is read as
        on Costs (common.money_text): a comma before groups of three digits is in thousands ("1,250", "12,500.00"), one
        before one or two digits at the end a decimal comma ("12,50" 12.50); any other comma is refused, saying how to
        write it. "12,5000" was read as 12.5."""
        from server import manual_items
        def money(typed):
            r = manual_items.Reader(1, "payment", {"amount": typed}, {}, {}, set())
            return r.money("amount"), r.fields
        for typed, want in (("12,50", 12.5), ("12,5", 12.5), ("1,250", 1250), ("12,500.00", 12500), ("$1,250.75", 1250.75),
                            ("60", 60), ("12.50", 12.5), ("1 250", 1250)):
            with self.subTest(typed):
                self.assertEqual(money(typed), (want, {}))
        for typed in ("1,2,3", "12,5000", "1234,500", "0,500", "1.234,50", "12 50", "1 2,50", "1, 250"):
            with self.subTest(typed):
                self.assertEqual(money(typed), (None, {"amount": f"has an amount that can't be read ({typed}): write commas only "
                                                                 "between thousands and a point before the cents, such as 1,250.00 or 12.50"}))
        r = self.items([{"kind": "payment", "date": "2026-06-01", "payee": "Lakeside Clinic (fictional)", "amount": "12,5000"}], save=False)
        self.assertFalse(r.json()["items"][0]["ok"], r.text)
        self.assertIn("can't be read (12,5000)", r.json()["items"][0]["fields"]["amount"])

    def test_a_refund_is_typed_as_a_payment_with_a_minus(self):
        """Money that came back: "-15" or "(15)" as a payment's amount is a refund, taken off what was paid; a claim's
        amounts stay refused below zero."""
        out = self.items([{"kind": "payment", "date": "2026-06-01", "payee": "Lakeside Clinic (fictional)", "amount": a}
                          for a in ("-15", "(15.50)", "-$1,200", "--15", "-", "()")], save=False).json()["items"]
        self.assertEqual([x["ok"] for x in out], [True, True, True, False, False, False], out)
        self.assertIn("$15.00 refund", out[0]["summary"])
        r = self.items([{"kind": "payment", "date": "2026-06-01", "payee": "Refund Clinic (fictional)", "amount": "-$1,200"}])
        self.assertEqual(r.status_code, 200, r.text)
        try:
            pays = self.data(self.pid)["outOfPocket"]["payments"]
            self.assertEqual([p["amount"] for p in pays if p["payee"].startswith("Refund")], [-1200.0])
        finally:
            self.robin.post(f"/api/profiles/{self.pid}/imports/{r.json()['import_id']}/undo", headers=H)
        r = self.items([{"kind": "claim", "date": "2026-06-01", "provider": "Lakeside Clinic (fictional)", "billed": "-15"}], save=False)
        self.assertIn("isn't an amount", r.json()["items"][0]["fields"]["billed"])

    def test_a_result_dated_after_today_is_questioned(self):
        """#1356: a lab result typed with a year wrong (2028 for 2026) went in with no question and became the latest
        draw the Overview reported. Refused as a home reading's is, with a day's slack for a time zone ahead."""
        from datetime import date, timedelta
        before = count(self.bad_pid)
        ahead, tomorrow = (date.today() + timedelta(days=2)).isoformat(), (date.today() + timedelta(days=1)).isoformat()
        r = self.post([{"date": "2026-01-05", "test": "LDL Cholesterol", "value": "130.5", "unit": "mg/dL"},
                       {"date": ahead, "test": "LDL Cholesterol", "value": "99", "unit": "mg/dL", "range": "<100"}], pid=self.bad_pid)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["problems"], [f"Row 2 has a date after today ({ahead})."])
        self.assertEqual([x["ok"] for x in r.json()["rows"]], [True, False])
        self.assertEqual(count(self.bad_pid), before)
        r = self.post([{"date": tomorrow, "test": "LDL Cholesterol", "value": "99", "unit": "mg/dL"}], save=False, pid=self.bad_pid)
        self.assertEqual(r.json()["problems"], [])   # tomorrow: today somewhere ahead of the server's time zone

    def test_checking_saves_nothing_and_says_what_each_row_became(self):
        before = count(self.pid)
        r = self.post([{"date": "2026-03-01", "test": "hgb", "value": "18.1 H", "unit": "g/dL", "range": "13.5-17.5"},
                       {"date": "2026-03-01", "test": "Urine Protein", "value": "Trace", "range": "around normal"}], save=False)
        self.assertEqual(r.status_code, 200, r.text)
        a, b = r.json()["rows"]
        self.assertEqual({k: a[k] for k in ("ok", "date", "name", "value", "low", "high", "flag")},
                         {"ok": True, "date": "2026-03-01", "name": "Hemoglobin", "value": 18.1, "low": 13.5, "high": 17.5, "flag": "H"})
        self.assertEqual((b["value"], b["text"]), (None, "Trace"))
        self.assertTrue(any("text result" in n for n in b["notes"]) and any("range couldn't be read" in n for n in b["notes"]), b)
        self.assertEqual(r.json()["problems"], [])
        self.assertEqual(count(self.pid), before)

    def test_a_one_sided_range_says_its_edge(self):
        """#826: each row's range with its edge (common.range_edge, #780), for the page to say it as Labs does: "<5"
        leaves 5 out of it (5 is High), "<=5" keeps it; ">60" leaves 60 out (60 is Low), ">=60" keeps it; a range of two
        limits has none. The page said "under 5" for "<5" and "<=5" alike."""
        rows = [{"date": "2026-03-02", "time": f"{8 + i:02d}:00", "test": t, "value": v, "unit": u, "range": rg}
                for i, (t, v, u, rg) in enumerate([("CRP", "5", "mg/L", "<5"), ("CRP", "5", "mg/L", "<=5"), ("eGFR", "60", "mL/min", ">60"),
                                                   ("eGFR", "60", "mL/min", ">=60"), ("Potassium", "5.2", "mmol/L", "3.5-5.1")])]
        r = self.post(rows, save=False)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([[x["low"], x["high"], x["edge"], x["flag"]] for x in r.json()["rows"]],
                         [[None, 5, "<", "H"], [None, 5, "", ""], [60, None, ">", "L"], [60, None, "", ""], [3.5, 5.1, "", "H"]])

    def test_a_pasted_flag_is_read_by_the_one_rule(self):
        """#835: a flag as pasted ("Abnormal", "A", "AA", "Critical", "Yes", "Y", "No", "High", "Critical high", a
        sentence the rule doesn't read) is sent as it is and read by the one rule (common.report_flag), as a spreadsheet's
        Flag column is: kept "A" inside the range, placed by it past it, the rest by the range alone, and noted only
        where it isn't a flag the rule reads. A flag up to 60 characters is taken, as a pasted cell may be."""
        flags = ["Abnormal", "A", "AA", "Critical", "Yes", "Y", "No", "High", "Critical high", "Abnormal", "Yes", "see the comment below this"]
        values = ["14"] * 9 + ["19", "12", "14"]
        r = self.post([{"date": "2026-03-02", "time": f"08:{i:02d}", "test": "Vitamin Q (fictional)", "value": v, "unit": "ng/mL",
                        "range": "13 - 17", "flag": f} for i, (f, v) in enumerate(zip(flags, values))], save=False)
        self.assertEqual(r.status_code, 200, r.text)
        got = [(x["flag"], [n for n in x["notes"] if "flag" in n]) for x in r.json()["rows"]]
        self.assertEqual([f for f, _ in got], ["A", "A", "A", "A", "A", "A", "", "H", "H", "H", "L", ""])
        self.assertEqual([bool(n) for _, n in got], [False] * 11 + [True], got)

    def test_roles_and_csrf(self):
        row = [{"date": "2026-04-01", "test": "WBC", "value": "7.0", "unit": "K/uL"}]
        before = count(self.pid)
        r = self.post(row, c=self.kim)
        self.assertEqual(r.status_code, 403, r.text)   # a viewer can't save
        self.assertEqual(self.post(row, save=False, c=self.kim).status_code, 403)
        self.assertEqual(count(self.pid), before)
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"rows": row, "save": True})   # no X-Sanguity
        self.assertEqual(r.status_code, 403)
        self.assertEqual(count(self.pid), before)
        self.assertEqual(self.post(row, c=self.ash).status_code, 200)   # an editor can
        self.assertEqual(count(self.pid)["imports"], before["imports"] + 1)
        self.assertEqual(self.post(row, pid=self.csv_pid, c=self.ash).status_code, 404)   # not shared with them
        self.assertEqual(client().get("/api/lab-names").status_code, 401)

    def test_lab_names_and_limits(self):
        names = self.kim.get("/api/lab-names").json()
        self.assertIn("Hemoglobin", names)
        self.assertNotIn("HGB", names)   # canonical names only
        self.assertEqual(names, sorted(names, key=str.lower))
        r = self.post([{"date": "2026-01-01", "test": "WBC", "value": "5"}] * 201)
        self.assertEqual(r.status_code, 422)
        r = self.post([{"date": "2026-01-01", "test": "x" * 500, "value": "5"}])
        self.assertEqual(r.status_code, 422)

    # ---------------------------------------------------------------- every other kind of record

    def items(self, items, save=True, pid=None, c=None, rows=None, **extra):
        body = {"items": items, "save": save, **extra}
        if rows is not None:
            body["rows"] = rows
        return (c or self.robin).post(f"/api/profiles/{pid or self.pid}/manual", json=body, headers=H)

    def test_a_lone_surrogate_typed_is_refused_not_stored(self):   # #1561, #1892
        """A typed record whose text holds a lone surrogate (JSON's "\\ud800") is refused with a 400, as the journal's
        note is, never saved with U+FFFD in its place; an imported file's is (test_import_history)."""
        imports = lambda: self.robin.get(f"/api/profiles/{self.pid}/imports").json()["imports"]  # noqa: E731
        before = imports()
        for save in (True, False):
            body = {"save": save, "keep_duplicates": True, "items": [{"kind": "procedure", "date": "2026-05-11", "title": "Biopsy",
                                             "text": "Tolerated well \ud800"}]}
            r = self.robin.post(f"/api/profiles/{self.pid}/manual", content=json.dumps(body).encode(),
                                headers={**H, "Content-Type": "application/json"})
            self.assertEqual((r.status_code, r.json()["detail"]), (400, "The text has a character that can't be saved."), save)
        self.assertEqual(imports(), before, "nothing saved")

    def upload(self, pid, name, content):
        """A file sent the way the page sends one: a new upload, the file, finished."""
        up = self.robin.post(f"/api/profiles/{pid}/uploads", headers=H).json()["id"]
        r = self.robin.put(f"/api/profiles/{pid}/uploads/{up}/files", params={"path": name}, content=content, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/uploads/{up}/finish", headers=H).status_code, 200)
        return up

    def watch(self, pid):
        r = self.robin.get(f"/api/profiles/{pid}/watch")
        return None if r.status_code == 204 else r.json()

    def test_each_kind_lands_where_the_page_reads_it(self):
        pid = self.kinds_pid
        r = self.items([
            {"kind": "visit", "date": "2026-05-04", "time": "09:30", "title": "Follow-up visit", "who": "Dr. Ada Quill (fictional)",
             "where": "Lakeside Clinic (fictional)", "dx": "Anemia", "note": "Recheck in 3 months."},
            {"kind": "stay", "admit": "2026-05-10", "admit_time": "21:40", "discharge": "2026-05-13", "where": "Harbor Hospital (fictional)",
             "how": "Emergency", "note": "Discharged home."},
            {"kind": "procedure", "date": "2026-05-11", "title": "Bone marrow biopsy", "where": "Harbor Hospital (fictional)", "text": "Tolerated well."},
            {"kind": "imaging", "date": "2026-05-12", "title": "Chest X-ray", "who": "Dr. Ben Ito (fictional)", "text": "No acute findings."},
            {"kind": "study", "date": "2026-05-14", "title": "Pathology report", "text": "Normal cellularity."},
            {"kind": "med", "name": "Ferrous sulfate 325 mg tablet", "instructions": "1 tablet daily", "start": "2026-05-04",
             "stop": "2026-08-04", "prescriber": "Dr. Ada Quill (fictional)"},
            {"kind": "rx", "date": "2026-05-05", "drug": "Ferrous sulfate 325 mg tablet", "pharmacy": "Corner Pharmacy (fictional)",
             "supply": "30", "billed": "$12.00", "paid": "8", "owe": "4.00", "insurer": "Example Health (fictional)"},
            {"kind": "problem", "name": "Iron deficiency anemia", "status": "Active", "since": "2026-05-04"},
            {"kind": "immunization", "date": "2026-05-04", "vaccine": "Influenza vaccine", "dose": "1", "site": "Left arm",
             "lot": "FICT-0099", "who": "Sam Ortega, RN (fictional)", "where": "Lakeside Clinic (fictional)"},
            {"kind": "claim", "date": "2026-05-04", "provider": "Lakeside Clinic (fictional)", "title": "Office visit",
             "billed": "$240.00", "paid": "180", "owe": "60", "ded": "45", "status": "Paid", "insurer": "Example Health (fictional)"},
            {"kind": "payment", "date": "2026-06-01", "payee": "Lakeside Clinic (fictional)", "amount": "60", "group": "Medical bills"},
            {"kind": "upcoming", "date": "2026-12-03", "time": "10:00", "title": "Follow-up visit", "who": "Dr. Ada Quill (fictional)",
             "where": "Lakeside Clinic (fictional)"},
            {"kind": "vitals", "date": "2026-05-04", "time": "09:35", "where": "Lakeside Clinic (fictional)", "bp": "118/76", "hr": "72",
             "temp": "37", "temp_unit": "C", "height": "170", "height_unit": "cm", "spo2": "98", "weight": "80", "weight_unit": "kg"},
            {"kind": "home", "date": "2026-05-06", "weight": "176.4", "steps": "8,210"},
            {"kind": "workout", "date": "2026-05-06", "time": "07:00", "minutes": "40", "activity": "Brisk walk"},
        ], pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["counts"]["typed"], {"claim": 1, "home": 1, "imaging": 1, "immunization": 1, "med": 1, "payment": 1, "problem": 1, "procedure": 1,
                                                "rx": 1, "stay": 1, "study": 1, "upcoming": 1, "visit": 1, "vitals": 1, "workout": 1})
        self.assertEqual((j["counts"]["watch_days"], j["counts"]["workouts"]), (1, 1))
        # #317: each summary split at its own dates (at the odd places, as stored), for the page to write those in the
        # person's format and the rest as typed
        for x in j["items"]:
            self.assertEqual("".join(x["summary_parts"]), x["summary"], x)
            self.assertTrue(all(re.fullmatch(r"\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?", d) for d in x["summary_parts"][1::2]), x)
        parts = {x["kind"]: x["summary_parts"] for x in j["items"]}
        self.assertEqual(parts["visit"][:3], ["", "2026-05-04 09:30", " · Follow-up visit · Dr. Ada Quill (fictional) · Lakeside Clinic (fictional)"])
        self.assertEqual(parts["stay"], ["", "2026-05-10", " to ", "2026-05-13", " · 3 nights · Harbor Hospital (fictional) · Emergency"])
        self.assertEqual(parts["problem"], ["Iron deficiency anemia · Active · since ", "2026-05-04", ""])
        typed = self.items([{"kind": "visit", "date": "2026-05-04", "title": "Scan 2026-05-01\x00 follow-up"}], save=False, pid=pid).json()
        self.assertEqual(typed["items"][0]["summary_parts"], ["", "2026-05-04", " · Scan 2026-05-01 follow-up"])   # a typed date isn't one
        data = self.data(pid)
        ev = {e["k"]: e for e in data["events"]}
        det = lambda k: data["details"][str(ev[k]["id"])]
        self.assertTrue(all(e["key"].startswith("manual:h:") for e in data["events"]), [e["key"] for e in data["events"]])
        self.assertEqual((ev["visit"]["t"], ev["visit"]["title"], ev["visit"]["sub"]),
                         ("2026-05-04T09:30:00", "Follow-up visit", "Dr. Ada Quill (fictional) · Lakeside Clinic (fictional)"))
        self.assertEqual({k: det("visit")[k] for k in ("type", "who", "where", "dx", "note", "procs")},
                         {"type": "visit", "who": "Dr. Ada Quill (fictional)", "where": "Lakeside Clinic (fictional)", "dx": "Anemia",
                          "note": "Recheck in 3 months.", "procs": []})
        self.assertEqual((ev["stay"]["t"], ev["stay"]["end"]), ("2026-05-10T21:40:00", "2026-05-13T23:59:00"))
        self.assertIn("3 nights", ev["stay"]["sub"])
        self.assertEqual({k: det("stay")[k] for k in ("type", "where", "admission", "note")},
                         {"type": "stay", "where": "Harbor Hospital (fictional)", "admission": "Emergency", "note": "Discharged home."})
        self.assertTrue(det("stay")["discharge"])   # the drawer shows admit and discharge times from it
        for k, text in (("procedure", "Tolerated well."), ("imaging", "No acute findings."), ("study", "Normal cellularity.")):
            self.assertEqual((det(k)["type"], det(k)["report"]), ("result", [["Findings", text, 0]]))
        self.assertEqual(det("imaging")["provider"], "Dr. Ben Ito (fictional)")
        self.assertEqual((ev["med"]["t"], det("med")["instructions"], det("med")["status"], det("med")["end"][:10], det("med")["prescriber"]),
                         ("2026-05-04T12:00:00", "1 tablet daily", "Stopped", "2026-08-04", "Dr. Ada Quill (fictional)"))
        costs = {c["kind"]: c for c in data["costs"]}
        self.assertEqual({k: costs["pharmacy"][k] for k in ("id", "d", "billed", "paid", "owe", "cat", "title")},
                         {"id": ev["rx"]["id"], "d": "2026-05-05", "billed": 12.0, "paid": 8.0, "owe": 4.0, "cat": "Pharmacy",
                          "title": "Ferrous sulfate 325 mg tablet"})
        self.assertEqual((det("rx")["type"], det("rx")["kind"]), ("claim", "Pharmacy"))
        self.assertEqual({k: costs["medical"][k] for k in ("id", "d", "ins", "billed", "paid", "owe", "status", "cat", "prov", "title")},
                         {"id": ev["claim"]["id"], "d": "2026-05-04", "ins": "Example Health (fictional)", "billed": 240.0, "paid": 180.0,
                          "owe": 60.0, "status": "Paid", "cat": "Doctor visits", "prov": "Lakeside Clinic (fictional)", "title": "Office visit"})
        self.assertEqual((det("claim")["type"], det("claim")["kind"], det("claim")["visit"]),
                         ("claim", "Medical", {"date": "2026-05-04", "provider": "Lakeside Clinic (fictional)"}))
        # #1163: the part toward the deductible, typed: the Costs row's ded, as an EOB gives it; the fill typed none
        self.assertEqual((costs["medical"]["ded"], det("claim")["deductible"], "ded" in costs["pharmacy"]), (45.0, 45.0, False))
        # #179: an immunization typed in has the detail the C-CDA and FHIR importers give one
        self.assertEqual((ev["immunization"]["t"], ev["immunization"]["title"], ev["immunization"]["sub"]),
                         ("2026-05-04T12:00:00", "Influenza vaccine", "Dose 1 · Sam Ortega, RN (fictional) · Lakeside Clinic (fictional)"))
        self.assertEqual(det("immunization"), {"type": "immunization", "vaccine": "Influenza vaccine", "dose": "1", "site": "Left arm",
                                               "lot": "FICT-0099", "performer": "Sam Ortega, RN (fictional)",
                                               "where": "Lakeside Clinic (fictional)", "src": "Typed in"})
        self.assertEqual({k: data["problems"][0][k] for k in ("name", "status", "date", "type")},
                         {"name": "Iron deficiency anemia", "status": "Active", "date": "2026-05-04", "type": "Diagnosis"})
        pay = data["outOfPocket"]["payments"][0]
        self.assertEqual({k: pay[k] for k in ("d", "payee", "amount", "group", "est")},
                         {"d": "2026-06-01", "payee": "Lakeside Clinic (fictional)", "amount": 60.0, "group": "Medical bills", "est": False})
        self.assertEqual({k: data["upcoming"][0][k] for k in ("t", "title", "who", "where")},
                         {"t": "2026-12-03T10:00:00", "title": "Follow-up visit", "who": "Dr. Ada Quill (fictional)", "where": "Lakeside Clinic (fictional)"})
        labs = {s["name"]: s for s in data["labs"]}
        self.assertEqual({n: (labs[n]["panel"], labs[n]["key"], labs[n]["unit"], labs[n]["pts"][0][1]) for n in labs},
                         {"Blood pressure, systolic": ("Vitals", "loinc:8480-6", "mmHg", 118), "Blood pressure, diastolic": ("Vitals", "loinc:8462-4", "mmHg", 76),
                          "Heart rate (clinic)": ("Vitals", "loinc:8867-4", "bpm", 72), "Temperature": ("Vitals", "loinc:8310-5", "°F", 98.6),
                          "Height": ("Vitals", "loinc:8302-2", "in", 66.9), "SpO2 (clinic)": ("Vitals", "loinc:59408-5", "%", 98)})
        self.assertEqual(labs["Heart rate (clinic)"]["pts"][0], ["2026-05-04T09:35:00", 72, None, None, "", "72 bpm", "Typed in"])
        self.assertEqual(data["clinicWeights"], [["2026-05-04T09:35:00", 176.4, "Lakeside Clinic (fictional)"]])
        w = self.watch(pid)
        self.assertEqual({m["key"]: (m["group"], m["unit"], m["pts"]) for m in w["metrics"]},
                         {"weight": ("Body", "lb", [["2026-05-06", 176.4]]), "steps": ("Activity", "steps", [["2026-05-06", 8210]])})
        self.assertEqual({m["key"]: m.get("typed") for m in w["metrics"]}, {"weight": ["2026-05-06"], "steps": ["2026-05-06"]},
                         "marked as typed in: a weight typed in is never judged as a scale's (#783)")
        self.assertEqual({k: w["exercise"][0][k] for k in ("start", "end", "name", "kind", "minutes")},
                         {"start": "2026-05-06T07:00:00", "end": "2026-05-06T07:40:00", "name": "Brisk walk", "kind": "brisk_walk", "minutes": 40})
        self.assertTrue(w["exercise"][0]["key"].startswith("manual:h:"))
        db = dbm.connect()
        try:
            log = activity.for_profile(db, pid, action="import")[0]
            self.assertEqual((log["detail"]["importer"], log["detail"]["counts"]["typed"]["visit"]), ("manual", 1))
        finally:
            db.close()

    def test_mixed_kinds_one_import_and_undo_removes_all(self):
        pid = self.mixed_pid
        letter = pdf("A fictional letter")
        up = self.upload(pid, "letter.pdf", letter)
        before = count(pid)
        r = self.items([{"kind": "visit", "date": "2026-07-01", "title": "Annual exam", "where": "Lakeside Clinic (fictional)"},
                        {"kind": "home", "date": "2026-07-02", "steps": "5000"},
                        {"kind": "document", "date": "2026-07-01", "title": "Referral letter", "doctype": "letter",
                         "where": "Lakeside Clinic (fictional)", "upload": str(up), "file": "letter.pdf"}],
                       rows=[{"date": "2026-07-01", "test": "WBC", "value": "6.2", "unit": "K/uL"}], pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        iid = r.json()["import_id"]
        self.assertEqual(r.json()["counts"]["documents"], 1)
        after = count(pid)
        self.assertEqual(after["imports"], before["imports"] + 1)   # one import for all of it
        data = self.data(pid)
        doc = next(e for e in data["events"] if e["k"] == "letter")
        d = data["details"][str(doc["id"])]
        self.assertEqual((d["type"], d["ext"]), ("file", "pdf"))
        got = self.robin.get("/" + d["url"])
        self.assertEqual((got.status_code, got.content, got.headers["content-type"]), (200, letter, "application/pdf"))
        # the file is kept sealed on disk, as the upload stored it
        db = dbm.connect()
        try:
            path = crypto.dec(db.execute("SELECT path FROM documents WHERE import_id=?", (iid,)).fetchone()["path"])
        finally:
            db.close()
        self.assertTrue(os.path.isfile(path))
        with open(path, "rb") as f:
            raw = f.read()
        self.assertNotIn(b"%PDF", raw)
        self.assertNotIn(b"fictional letter", raw)
        self.assertTrue(crypto.file_is_encrypted(path))
        self.assertTrue(self.watch(pid))
        r = self.robin.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(count(pid), before)
        self.assertIsNone(self.watch(pid))   # the steps went with it
        self.assertFalse(os.path.exists(path))   # and the document's file, its upload discarded
        self.assertFalse(os.path.isdir(uploads.folder(pid, up)))
        self.assertEqual(self.robin.get("/" + d["url"]).status_code, 404)

    def test_the_history_counts_what_was_typed(self):
        """#517: a typed problem, appointment and payment were no records in Import history (they're in the profile's
        lists, not rows), a vitals entry 3 results in 3 tests: each is counted as the save counted it, by kind; one saved
        before the save's counts were kept counts the lists' entries."""
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, "Robin history (fictional)", owner_id=db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
        finally:
            db.close()
        typed = [{"kind": "problem", "name": "Iron deficiency anemia", "status": "Active", "since": "2026-05-04"},
                 {"kind": "upcoming", "date": "2026-12-03", "time": "10:00", "title": "Follow-up visit"},
                 {"kind": "payment", "date": "2026-06-01", "payee": "Lakeside Clinic (fictional)", "amount": "60"},
                 {"kind": "vitals", "date": "2026-05-04", "time": "09:35", "bp": "118/76", "hr": "72"}]
        ids = []
        for it in typed:
            r = self.items([it], pid=pid)
            self.assertEqual(r.status_code, 200, r.text)
            ids.append(r.json()["import_id"])
        hist = {e["id"]: e for e in self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"]}
        self.assertEqual([hist[i]["counts"]["typed"] for i in ids], [{"problem": 1}, {"upcoming": 1}, {"payment": 1}, {"vitals": 1}])
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                db.execute("UPDATE imports SET note=NULL WHERE profile_id=?", (pid,))
        finally:
            db.close()
        hist = {e["id"]: e for e in self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"]}
        self.assertEqual([hist[i]["counts"].get(k) for i, k in zip(ids, ("problems", "upcoming", "payments"))], [1, 1, 1])
        r = self.robin.post(f"/api/profiles/{pid}/imports/{ids[1]}/undo", headers=H)   # undone, it's still counted
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["counts"].get("upcoming"), 1)

    def test_typed_records_already_there_are_flagged_and_left_out(self):
        pid = self.dup_pid
        visit = {"kind": "visit", "date": "2026-08-01", "time": "10:00", "title": "Office visit", "where": "Lakeside Clinic (fictional)"}
        claim = {"kind": "claim", "date": "2026-08-01", "provider": "Lakeside Clinic (fictional)", "title": "Office visit", "billed": "200"}
        steps = {"kind": "home", "date": "2026-08-01", "steps": "4000"}
        row = {"date": "2026-08-01", "test": "WBC", "value": "6.0", "unit": "K/uL"}
        self.assertEqual(self.items([visit, claim, steps], rows=[row], pid=pid).status_code, 200)
        before = count(pid)
        problem = {"kind": "problem", "name": "Hypertension", "since": "2026-08-01"}
        r = self.items([dict(visit, title="  office VISIT "), claim, steps, problem], rows=[row], save=False, pid=pid)
        j = r.json()
        self.assertEqual([x["duplicate"] for x in j["items"]], [True, True, True, False])   # the same, typed again
        self.assertEqual([x["duplicate"] for x in j["rows"]], [True])
        self.assertEqual(j["duplicates"], 4)
        r = self.items([visit, claim, steps], rows=[row], pid=pid)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("in this profile already", r.json()["detail"])
        self.assertEqual(count(pid), before)
        r = self.items([visit, claim, problem], pid=pid)   # the new one is saved; the others are left out
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["skipped"], r.json()["counts"]["typed"]), (2, {"problem": 1}))
        self.assertEqual(count(pid)["events"], before["events"])
        r = self.items([visit], pid=pid, keep_duplicates=True)   # saved again, as asked
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(count(pid)["events"], before["events"] + 1)

    def test_the_same_records_saved_twice_at_once_are_saved_once(self):
        """Two tabs (or a double click) save the same visit and result at once, both checked before either saved: one
        is saved, the other refused saying why, with nothing saved (#592)."""
        import threading
        from unittest import mock
        from server import routes_manual
        pid = self.dup_pid
        visit = {"kind": "visit", "date": "2026-08-12", "title": "Race visit", "where": "Lakeside Clinic (fictional)"}
        row = {"date": "2026-08-12", "test": "Ferritin", "value": "41", "unit": "ng/mL", "range": "15-150"}
        before = count(pid)
        both, real, calls, lock = threading.Barrier(2, timeout=10), routes_manual._duplicates, [0], threading.Lock()

        def checked(*a):   # each save's first check waits for the other's: both see the profile without them
            with lock:
                calls[0] += 1
                first = calls[0] <= 2
            got = real(*a)
            if first:
                both.wait()
            return got
        out = {}
        tabs = {n: self.login("robin") for n in (1, 2)}
        with mock.patch.object(routes_manual, "_duplicates", checked):
            ts = [threading.Thread(target=lambda n=n: out.__setitem__(n, self.items([visit], rows=[row], pid=pid, c=tabs[n])))
                  for n in tabs]
            [t.start() for t in ts]
            [t.join(30) for t in ts]
        codes = sorted(out[n].status_code for n in tabs)
        self.assertEqual(codes, [200, 409], [out[n].text for n in tabs])
        refused = next(out[n] for n in tabs if out[n].status_code == 409)
        self.assertIn("Nothing was saved", refused.json()["detail"])
        after = count(pid)
        self.assertEqual((after["imports"], after["events"] - before["events"]), (before["imports"] + 1, 3), after)   # one save's: the visit, the lab day, its result
        self.assertEqual(after["results"], before["results"] + 1)
        r = self.items([visit], rows=[row], pid=pid)   # saved again, it's found already there, as ever
        self.assertEqual(r.status_code, 400, r.text)

    def test_an_import_saved_while_the_same_rows_are_typed_in(self):
        """An upload's review saved by the import worker while the same results are typed in: the worker's duplicates
        are found under the write lock, so the rows typed in wait for it, are found there, and nothing is saved twice
        (#592)."""
        import threading
        from unittest import mock
        from server import jobs, preview
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = prof.create_profile(db, "Robin at once (fictional)", owner_id=uid)
            up = uploads.create(db, pid, None)
            with open(CSV, "rb") as f:
                uploads.add_file(db, pid, up, "labs.csv", io.BytesIO(f.read()))
            uploads.finish(db, pid, up)
        finally:
            db.close()
        jid = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H).json()["id"]
        end = time.time() + 20
        while self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()["state"] != "preview":
            self.assertLess(time.time(), end)
            time.sleep(0.05)
        typed, real = {}, preview.find

        def found(*a):   # the worker's save, once it has looked for duplicates: the same rows typed in, meanwhile
            got = real(*a)
            if threading.current_thread() is not threading.main_thread() and "t" not in typed:
                typed["t"] = threading.Thread(target=lambda: typed.__setitem__("r", self.post(TYPED, pid=pid)))
                typed["t"].start()
                typed["t"].join(1.5)   # done by now unless it waits for the worker's write lock
            return got
        with mock.patch.object(jobs.preview, "find", found):
            self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json={}, headers=H).status_code, 202)
            while (j := self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json())["state"] not in ("done", "failed"):
                self.assertLess(time.time(), end + 20, j)
                time.sleep(0.05)
            typed["t"].join(20)
        self.assertEqual(j["state"], "done", j)
        self.assertIn(typed["r"].status_code, (400, 409), typed["r"].text)   # found there: nothing typed saved
        self.assertEqual(count(pid)["imports"], 1, "the rows typed in weren't saved again as an import of their own")

    def test_bad_fields_refused_with_reasons_and_nothing_saved(self):
        pid = self.refuse_pid
        before = count(pid)
        r = self.items([{"kind": "visit", "date": "2026-13-40", "title": "Visit"},
                        {"kind": "claim", "date": "2026-02-01", "provider": "Clinic (fictional)", "billed": "lots"},
                        {"kind": "vitals", "date": "2026-02-01", "bp": "120", "hr": "720"},
                        {"kind": "med", "instructions": "daily"},
                        {"kind": "stay", "admit": "2026-02-05", "discharge": "2026-02-01"},
                        {"kind": "document", "date": "2026-02-01", "title": "Scan", "upload": "999999", "file": "scan.pdf"},
                        {"kind": "telepathy", "date": "2026-02-01"},
                        {"kind": "visit", "date": "2026-02-02", "title": "Fine visit"},
                        {"kind": "visit", "date": "2026-02-02", "title": "Fine visit"}],
                       rows=[{"date": "2026-02-01", "test": "WBC", "value": "6"}], pid=pid)
        self.assertEqual(r.status_code, 400, r.text)
        j = r.json()
        fields = [x["fields"] for x in j["items"]]
        self.assertEqual(fields[0], {"date": "has a date that couldn't be read (2026-13-40)"})
        self.assertEqual(fields[1], {"billed": "has an amount billed that isn't an amount (lots)"})
        self.assertEqual(set(fields[2]), {"bp", "hr"})
        self.assertEqual(set(fields[3]), {"name", "start"})
        self.assertEqual(fields[4], {"discharge": "has a discharge before the admission"})
        self.assertEqual(set(fields[5]), {"upload"})
        self.assertIn("kind", fields[6])
        self.assertEqual([x["ok"] for x in j["items"]], [False] * 7 + [True, False])
        self.assertEqual(j["items"][8]["problems"], ["repeats record 8"])
        self.assertTrue(j["detail"].startswith("Record 1 (visit) has a date that couldn't be read") and j["detail"].endswith("Nothing was saved."), j["detail"])
        self.assertEqual(len(j["problems"]), 8)
        self.assertEqual(count(pid), before)   # not even the good ones
        self.assertIsNone(self.watch(pid))
        r = self.items([{"kind": "visit", "date": "03/04/2026", "title": "Which day?"}], pid=pid)
        self.assertIn("YYYY-MM-DD", r.json()["items"][0]["fields"]["date"])
        r = self.items([{"kind": "visit", "note": "x" * 5000, "date": "2026-02-02"}], pid=pid)
        self.assertIn("longer than", r.json()["items"][0]["fields"]["note"])
        r = self.items([{"kind": "visit"}, {"kind": "vitals", "temp_unit": "F", "weight_unit": "lb"}], pid=pid)   # empty records
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "There's nothing to save: type a result first."))
        self.assertEqual(self.items([{"kind": "visit", "date": "2026-01-01"}] * 101, pid=pid).status_code, 422)
        self.assertEqual(count(pid), before)

    def test_an_immunization_needs_its_vaccine_and_is_found_again(self):   # #179
        pid = self.refuse_pid
        r = self.items([{"kind": "immunization", "date": "2026-02-01", "dose": "2"}], save=False, pid=pid)
        self.assertEqual(r.json()["items"][0]["fields"], {"vaccine": "needs the vaccine's name"})
        imm = {"kind": "immunization", "date": "2026-02-01", "vaccine": "Tdap vaccine", "where": "Corner Pharmacy (fictional)"}
        self.assertEqual(self.items([imm], pid=pid).status_code, 200)
        r = self.items([dict(imm, vaccine=" tdap  VACCINE ")], save=False, pid=pid)
        self.assertEqual([x["duplicate"] for x in r.json()["items"]], [True])   # the same, typed again

    # ---------------------------------------------------------------- readings typed in at home, and height (#224)

    def home_profile(self, name, phone=None):
        """A profile of its own; with phone, a phone receiver's summary as its watch file (fictional readings)."""
        db = dbm.connect()
        try:
            owner = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            path = None
            if phone is not None:
                path = os.path.join(TMP, "phone", f"{name}.json")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                crypto.write_file(path, json.dumps(phone).encode())
            return prof.create_profile(db, f"Robin {name} (fictional)", owner_id=owner, watch_file=path)
        finally:
            db.close()

    def person(self, pid):
        return self.robin.get(f"/api/profiles/{pid}/person").json()

    def test_home_readings_join_the_phones_told_apart(self):
        # the phone's summary (watch/receiver.py's shape): a reading at 07:30 New York time, which is 11:30 UTC in May
        phone = {"tz": "America/New_York", "metrics": [], "exercise": [],
                 "bp_readings": [["2026-05-03T11:30:00+00:00", 131, 84, 70, "Cuff (fictional)", "Health Connect"]],
                 "temp_readings": [["2026-05-03T12:00:00+00:00", 36.8, None, "Apple Health"]]}
        pid = self.home_profile("home readings", phone)
        items = [{"kind": "home_bp", "date": "2026-05-04", "time": "07:30", "sys": "128", "dia": "82", "pulse": "64"},
                 {"kind": "home_glucose", "date": "2026-05-04", "time": "07:45", "glucose": "5.8", "glucose_unit": "mmol/L", "meal": "before"},
                 {"kind": "home_temp", "date": "2026-05-04", "time": "08:00", "temp": "99.1", "temp_unit": "F"},
                 {"kind": "home_spo2", "date": "2026-05-04", "time": "08:05", "spo2": "97 %"},
                 {"kind": "height", "date": "2026-05-04", "height": "172", "height_unit": "cm"}]
        j = self.items(items, save=False, pid=pid).json()
        self.assertEqual([x["ok"] for x in j["items"]], [True] * 5, j["items"])
        self.assertEqual([x["label"] for x in j["items"]], ["Blood pressure at home", "Blood glucose at home", "Temperature at home",
                                                           "Blood oxygen at home", "Height"])
        self.assertEqual([x["summary"] for x in j["items"]], [
            "2026-05-04 07:30 · 128/82 mmHg · pulse 64", "2026-05-04 07:45 · glucose 5.8 mmol/L · before a meal",
            "2026-05-04 08:00 · 99.1 °F", "2026-05-04 08:05 · SpO2 97%", "2026-05-04 · height 172 cm · into About this person's height history"])
        r = self.items(items, pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        c = r.json()["counts"]
        self.assertEqual((c["typed"], c["readings"], c["heights_set"]),
                         ({"height": 1, "home_bp": 1, "home_glucose": 1, "home_spo2": 1, "home_temp": 1}, 4, 1))
        w = self.watch(pid)
        # in the lists the phone's readings are in, beside them, "Typed in" where the phone's name their app
        self.assertEqual(w["bp_readings"], [["2026-05-03T11:30:00+00:00", 131, 84, 70, "Cuff (fictional)", "Health Connect"],
                                            ["2026-05-04T07:30:00", 128, 82, 64, None, "Typed in"]])
        self.assertEqual(w["temp_readings"], [["2026-05-03T12:00:00+00:00", 36.8, None, "Apple Health"],
                                              ["2026-05-04T08:00:00", 37.28, None, "Typed in"]])   # kept in °C
        self.assertEqual(w["glucose_readings"], [["2026-05-04T07:45:00", 104.49, None, "Typed in", "before"]])   # kept in mg/dL
        self.assertEqual(w["glucose_conv"]["si"][0], "mmol/L")   # shown in mmol/L when chosen (#41)
        self.assertEqual(w["spo2_readings"], [["2026-05-04T08:05:00", 97, None, "Typed in"]])
        self.assertEqual(w["tz"], "America/New_York")   # the receiver's file as it was, the typed readings beside it
        # the height went into About this person's history, not the import
        self.assertEqual(self.person(pid)["heights"], [{"date": "2026-05-04", "cm": 172, "unit": "cm"}])
        # the phone's own reading typed in (07:30 in New York, a minute off), and the same typed again: already there
        again = [{"kind": "home_bp", "date": "2026-05-03", "time": "07:31", "sys": "131", "dia": "84"}, items[0], items[4]]
        j = self.items(again, save=False, pid=pid).json()
        self.assertEqual([x["duplicate"] for x in j["items"]], [True, True, True])
        self.assertEqual(self.items(again, pid=pid).status_code, 400)
        # undone, the typed readings go; the phone's stay; the height stays in the history (a setting, not the import)
        iid = r.json()["import_id"]
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H).status_code, 200)
        w = self.watch(pid)
        self.assertEqual((w["bp_readings"], w["temp_readings"], w.get("glucose_readings"), w.get("spo2_readings")),
                         (phone["bp_readings"], phone["temp_readings"], None, None))
        self.assertEqual(len(self.person(pid)["heights"]), 1)

    def test_a_weight_typed_on_a_day_the_phones_scale_has_is_shown_said_so(self):
        """#822: a weight typed in for a day the phone's scale has one was saved, and shown nowhere: the receiver's file
        won the merge, drawn, tabled and sent with the scale's, and the check line said nothing. Now the one typed is
        the day's (and a step count's), the check line says what it replaces and that undoing the save brings it back,
        whichever came first (an export of that day saved after it leaves it shown); typed again, the later; undone,
        the scale's again."""
        from server import measures, records, watch_store
        phone = {"tz": "America/Chicago", "exercise": [], "metrics": [
            {"key": "weight", "name": "Weight", "unit": "lb", "group": "Body", "pts": [["2026-10-20", 160.4], ["2026-10-21", 160.6]]},
            {"key": "steps", "name": "Steps", "unit": "steps", "group": "Activity", "pts": [["2026-10-20", 6000]]}]}
        pid = self.home_profile("scale day", phone)
        day = lambda key, d: dict(map(tuple, next(m["pts"] for m in self.watch(pid)["metrics"] if m["key"] == key))).get(d)   # noqa: E731
        typed = [{"kind": "home", "date": "2026-10-20", "weight": "175.0", "weight_unit": "lb", "steps": "7,000"},
                 {"kind": "home", "date": "2026-10-22", "weight": "79.5", "weight_unit": "kg"}]   # a day the scale hasn't
        j = self.items(typed, save=False, pid=pid).json()
        self.assertEqual([(x["ok"], x["duplicate"], x["notes"]) for x in j["items"]], [
            (True, False, ["replaces the smart scale's 160.4 lb for that day (undoing this save brings it back)",
                           "replaces the phone's 6,000 steps for that day (undoing this save brings it back)"]), (True, False, [])])
        r = self.items(typed, pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((day("weight", "2026-10-20"), day("steps", "2026-10-20"), day("weight", "2026-10-21"), day("weight", "2026-10-22")),
                         (175.0, 7000, 160.6, 175.3), "the one typed shown on its day, the scale's on the others")
        w = self.watch(pid)
        self.assertEqual(next(m.get("typed") for m in w["metrics"] if m["key"] == "weight"), ["2026-10-20", "2026-10-22"])
        db = dbm.connect()
        try:   # what's sent and printed (the visit summary's, a share link's weights) is the same, said as typed in
            weights = measures._weights(measures.context(db, pid, {}, {}))
            # an Apple Health export of that day saved after it: the one typed is still the one shown
            with dbm.transaction(db):
                iid = records.store(db, pid, {"events": [], "labs": [], "details": {}, "costs": []}, "upload", fmt="apple-health")
                watch_store.save_import(db, pid, {"metrics": [{"key": "weight", "name": "Weight", "unit": "lb", "group": "Body",
                                                               "pts": [["2026-10-20", 161.0], ["2026-10-23", 161.2]]}], "exercise": []}, import_id=iid)
        finally:
            db.close()
        self.assertEqual([(d, round(kg / 0.45359237, 1), where) for d, kg, where in weights],
                         [("2026-10-20", 175.0, "typed in"), ("2026-10-21", 160.6, "smart scale"), ("2026-10-22", 175.3, "typed in")])
        self.assertEqual((day("weight", "2026-10-20"), day("weight", "2026-10-23")), (175.0, 161.2))
        # typed again for that day: the later, said so
        again = [{"kind": "home", "date": "2026-10-20", "weight": "174.2", "weight_unit": "lb"}]
        self.assertEqual(self.items(again, save=False, pid=pid).json()["items"][0]["notes"],
                         ["replaces the weight typed in before for that day (175 lb) (undoing this save brings it back)"])
        r2 = self.items(again, pid=pid)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(day("weight", "2026-10-20"), 174.2)
        # undone, newest first: the first typed, then the export's for that day (it came after the scale's), then the scale's
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{r2.json()['import_id']}/undo", headers=H).status_code, 200)
        self.assertEqual(day("weight", "2026-10-20"), 175.0)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{r.json()['import_id']}/undo", headers=H).status_code, 200)
        self.assertEqual((day("weight", "2026-10-20"), day("steps", "2026-10-20"), day("weight", "2026-10-22")), (160.4, 6000, None),
                         "the phone's file wins over an export, as before")
        self.assertIsNone(next(m.get("typed") for m in self.watch(pid)["metrics"] if m["key"] == "weight"))

    def test_a_reading_typed_again_for_its_time_corrects_it(self):
        pid = self.home_profile("corrected")
        first = {"kind": "home_bp", "date": "2026-06-01", "time": "21:10", "sys": "141", "dia": "92"}
        r1 = self.items([first], pid=pid)
        self.assertEqual(r1.status_code, 200, r1.text)
        fixed = dict(first, sys="131", dia="82")
        j = self.items([fixed], save=False, pid=pid).json()
        self.assertEqual((j["items"][0]["duplicate"], j["items"][0]["notes"]),
                         (False, ["replaces the reading typed in before for that time (undoing this save brings it back)"]))
        r2 = self.items([fixed], pid=pid)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(self.watch(pid)["bp_readings"], [["2026-06-01T21:10:00", 131, 82, None, None, "Typed in"]])   # once
        hist = self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"]
        self.assertEqual([h["counts"].get("readings") for h in hist], [1, 1])   # the history says what each save brought
        self.assertEqual([(h["origin"], h["by"]) for h in hist], [("manual", "robin")] * 2)   # who typed it in, not "command line" (#325)
        db = dbm.connect()   # a typed-in import from before imports.created_by (or its account removed): no name, not "command line"
        db.execute("UPDATE imports SET created_by=NULL WHERE id=?", (r1.json()["import_id"],))
        db.close()
        hist = {h["id"]: h for h in self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"]}
        self.assertEqual((hist[r1.json()["import_id"]]["by"], hist[r2.json()["import_id"]]["by"]), (None, "robin"))
        self.robin.post(f"/api/profiles/{pid}/imports/{r2.json()['import_id']}/undo", headers=H)
        self.assertEqual(self.watch(pid)["bp_readings"], [["2026-06-01T21:10:00", 141, 92, None, None, "Typed in"]])
        self.robin.post(f"/api/profiles/{pid}/imports/{r1.json()['import_id']}/undo", headers=H)
        self.assertIsNone(self.watch(pid))

    def test_home_readings_checked_with_clear_reasons(self):
        pid = self.home_profile("checked")
        r = self.items([
            {"kind": "home_bp", "date": "2026-06-01", "sys": "300", "dia": "80"},
            {"kind": "home_bp", "date": "2026-06-01", "sys": "80", "dia": "120", "pulse": "900"},
            {"kind": "home_bp", "date": "2026-06-01", "dia": "80"},
            {"kind": "home_glucose", "date": "2026-06-01", "glucose": "104", "glucose_unit": "mmol/L"},
            {"kind": "home_glucose", "date": "2026-06-01", "glucose": "5.8", "glucose_unit": "mg/dL"},
            {"kind": "home_glucose", "date": "2026-06-01", "glucose": "5000", "meal": "dinner"},
            {"kind": "home_temp", "date": "2026-06-01", "temp": "37.2", "temp_unit": "F"},
            {"kind": "home_temp", "date": "2026-06-01", "temp": "60", "temp_unit": "C"},
            {"kind": "home_spo2", "date": "2026-06-01", "spo2": "120"},
            {"kind": "home_spo2", "date": "2090-01-01", "spo2": "98"},
            {"kind": "height", "date": "2026-06-01", "height": "400", "height_unit": "cm"},
            {"kind": "height", "date": "2026-06-01", "height": "tall"},
        ], pid=pid)
        self.assertEqual(r.status_code, 400, r.text)
        f = [x["fields"] for x in r.json()["items"]]
        self.assertEqual(f[0], {"sys": "has a systolic pressure that doesn't look right (300; expected 50 to 260)"})
        self.assertEqual(f[1], {"dia": "is as high as the systolic or higher (120, 80): the systolic is the higher number, as in 120/80",
                                "pulse": "has a pulse that doesn't look right (900; expected 20 to 250)"})
        self.assertEqual(f[2], {"sys": "needs the systolic pressure (the higher number)"})
        self.assertEqual(f[3], {"glucose": "has a glucose reading that looks like mg/dL, not mmol/L (104): choose mg/dL, or check the number"})
        self.assertEqual(f[4], {"glucose": "has a glucose reading that looks like mmol/L, not mg/dL (5.8): choose mmol/L, or check the number"})
        self.assertEqual(set(f[5]), {"glucose", "meal"})
        self.assertIn("expected 20 to 600", f[5]["glucose"])
        self.assertEqual(f[6], {"temp": "has a temperature that looks like °C, not °F (37.2): choose °C, or check the number"})
        self.assertEqual(f[7], {"temp": "has a temperature that doesn't look right (60 °C; expected 30 to 45)"})
        self.assertEqual(f[8], {"spo2": "has an oxygen saturation (SpO2) that doesn't look right (120%; expected 50 to 100)"})
        self.assertEqual(f[9], {"date": "has a date after today (2090-01-01)"})
        self.assertIn("from 20 to 272 cm", f[10]["height"])
        self.assertEqual(f[11], {"height": "has a height that isn't a number (tall)"})
        self.assertIsNone(self.watch(pid))
        self.assertEqual(self.person(pid)["heights"], [])

    def test_a_height_typed_in_goes_into_the_history(self):
        pid = self.home_profile("height")
        self.assertEqual(self.robin.put(f"/api/profiles/{pid}/person", json={"birthDate": "1990-02-01"}, headers=H).status_code, 200)
        before = count(pid)["imports"]
        r = self.items([{"kind": "height", "date": "2026-03-01", "height": "5 ft 8 in", "height_unit": "in"}], pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["import_id"], r.json()["counts"]["heights_set"]), (None, 1))   # a height alone isn't an import
        self.assertEqual(count(pid)["imports"], before)
        self.assertEqual(self.person(pid)["heights"], [{"date": "2026-03-01", "cm": 172.72, "unit": "ftin"}])
        j = self.items([{"kind": "height", "date": "2026-03-01", "height": "68", "height_unit": "in"},
                        {"kind": "height", "date": "2026-03-02", "height": "173", "height_unit": "cm"}], save=False, pid=pid).json()
        self.assertEqual([x["duplicate"] for x in j["items"]], [True, False])
        r = self.items([{"kind": "height", "date": "2026-03-01", "height": "173", "height_unit": "cm"}], save=False, pid=pid)
        self.assertEqual(r.json()["items"][0]["notes"], ["replaces the height of that day in About this person (5 ft 8 in)"])
        r = self.items([{"kind": "height", "date": "1989-12-01", "height": "50"}], pid=pid)
        self.assertEqual((r.status_code, r.json()["items"][0]["fields"]),
                         (400, {"date": "has a date before the birth date in About this person (1990-02-01)"}))

    def test_viewer_cant_save_records(self):
        before = count(self.pid)
        item = [{"kind": "visit", "date": "2026-04-01", "title": "Visit typed by a viewer"}]
        self.assertEqual(self.items(item, c=self.kim).status_code, 403)
        self.assertEqual(self.items(item, save=False, c=self.kim).status_code, 403)
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"items": item, "save": True})   # no X-Sanguity
        self.assertEqual(r.status_code, 403)
        self.assertEqual(count(self.pid), before)


with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.jpg"), "rb") as _f:
    SCAN = _f.read()
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as _f:
    PNG = _f.read()
_GPS = (b"MM\x00*" + struct.pack(">IH", 8, 1) + struct.pack(">HHII", 0x8825, 4, 1, 26) + b"\0\0\0\0"
        + struct.pack(">H", 1) + struct.pack(">HHII", 0x0001, 2, 2, 0x4E000000) + b"\0\0\0\0" + b"GPS 51.5N fictional")
GPS_JPEG = SCAN[:2] + b"\xff\xe1" + struct.pack(">H", len(_GPS) + 8) + b"Exif\x00\x00" + _GPS + SCAN[2:]


def pdf(words, password=None):
    d = pdfdoc.Document(title=words)
    d.page().text(50, 740, words, size=12)
    out = d.output()
    if password:
        w, got = pypdf.PdfWriter(clone_from=io.BytesIO(out)), io.BytesIO()
        w.encrypt(password, algorithm="RC4-128")
        w.write(got)
        out = got.getvalue()
    return out


GIF = bytes.fromhex("47494638396101000100800000000000ffffff2c00000000010001000002024401003b")
HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40


class AttachedFiles(unittest.TestCase):
    """A file attached to a record typed in (a bill's, a payment's receipt, a letter) is checked and stored as the
    Documents page stores one (doc_add.check): a picture without its metadata, a PDF as sent, and what the page
    refuses refused in its words, nothing kept. Fictional data only."""

    @classmethod
    def setUpClass(cls):
        # weakened: only the app's thread that reads documents isn't started: it would read what these tests count and look at
        with mock.patch.object(ocr, "start"):
            cls.ctx = client().__enter__()
        cls.db = dbm.connect()
        password = "maple ferry quiet lantern"   # an account of its own: Manual makes the others
        cls.uid = accounts.create(cls.db, "attach", password=password)[0]
        cls.robin = client()
        assert cls.robin.post("/api/login", json={"username": "attach", "password": password}, headers=H).status_code == 200

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        self.pid = prof.create_profile(self.db, f"Robin {self._testMethodName} (fictional)", owner_id=self.uid)

    def upload(self, files):
        base = f"/api/profiles/{self.pid}/uploads"
        up = self.robin.post(base, headers=H).json()["id"]
        for name, data in files.items():
            r = self.robin.put(f"{base}/{up}/files", params={"path": name}, content=data, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.robin.post(f"{base}/{up}/finish", headers=H).status_code, 200)
        return up

    def letter(self, up, name, title="Bill: Harbor Imaging (fictional)"):
        return {"kind": "document", "date": "2026-07-01", "title": title, "upload": str(up), "file": name}

    def receipt(self, up, name, amount="60"):
        return {"kind": "payment", "date": "2026-07-01", "payee": "Lakeside Clinic (fictional)", "amount": amount,
                "upload": str(up), "file": name}

    def save(self, items, status=200, save=True, **more):
        r = self.robin.post(f"/api/profiles/{self.pid}/manual", json={"items": items, "save": save, **more}, headers=H)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def ups(self):
        """{upload id: its files' names} of the uploads not discarded; each has a folder, and no discarded one does."""
        out = {}
        for r in self.db.execute("SELECT id, state FROM uploads WHERE profile_id=?", (self.pid,)).fetchall():
            there = os.path.isdir(uploads.folder(self.pid, r["id"]))
            self.assertEqual(there, r["state"] != "discarded", (r["id"], r["state"]))
            if there:
                self.assertEqual(r["state"], "ready", r["id"])
                self.assertEqual(len(os.listdir(uploads.folder(self.pid, r["id"]))), len(uploads.manifest(self.db, self.pid, r["id"])))
                out[r["id"]] = uploads.manifest(self.db, self.pid, r["id"])
        return out

    def stored(self, iid):
        """[(the bytes the document's route gives, its ext, its sealed file)] of the import's documents."""
        data, out = whole(self.robin, self.pid), []
        for e in data["events"]:
            d = data["details"].get(str(e["id"])) or {}
            if e.get("imp") == iid and d.get("type") == "file":
                got = self.robin.get("/" + d["url"])
                self.assertEqual(got.status_code, 200)
                doc = d["url"].split("/documents/")[1].split("/")[0].split(".")[0].split("#")[0]
                path = crypto.dec(self.db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()["path"])
                out.append((got.content, d["ext"], path))
        return out

    def check_stripped(self, item_of):
        up = self.upload({"photo.jpg": GPS_JPEG})
        j = self.save([item_of(up, "photo.jpg")])
        ((got, ext, path),) = self.stored(j["import_id"])
        self.assertNotIn(b"GPS", got)
        self.assertNotIn(b"Exif", got)
        self.assertEqual((ext, ocr.dimensions(got)), ("jpg", ocr.dimensions(GPS_JPEG)))
        self.assertEqual(crypto.read_file(path), got)
        self.assertTrue(crypto.file_is_encrypted(path))
        ((new, names),) = self.ups().items()   # the upload sent, with the location, is gone
        self.assertNotEqual(new, up)
        self.assertEqual(names, ["photo.jpg"])
        z = zipfile.ZipFile(io.BytesIO(self.robin.get(f"/api/profiles/{self.pid}/export").content))
        self.assertEqual({n: z.read(n) for n in z.namelist() if n.startswith("uploads/")}, {f"uploads/{new}/photo.jpg": got})
        return j["import_id"]

    def test_a_bills_photo_loses_its_location_and_the_bill_finds_it(self):
        iid = self.check_stripped(self.letter)
        r = self.robin.post(f"/api/profiles/{self.pid}/costs/bills", headers=H, json={
            "service": "2026-07-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file_import": iid})
        self.assertEqual(r.status_code, 201, r.text)
        data = whole(self.robin, self.pid)
        (bill,) = data["oop"]["bills"]
        doc = next(e for e in data["events"] if e.get("imp") == iid)
        self.assertEqual(bill["file"], doc["id"])

    def test_a_receipts_photo_loses_its_location(self):
        self.check_stripped(self.receipt)

    def test_a_good_pdf_is_stored_byte_for_byte_in_the_upload_sent(self):
        good = pdf("A fictional bill")
        up = self.upload({"bill.pdf": good})
        j = self.save([self.letter(up, "bill.pdf")])
        self.assertEqual([x[:2] for x in self.stored(j["import_id"])], [(good, "pdf")])
        self.assertEqual(self.ups(), {up: ["bill.pdf"]})

    def test_the_bytes_say_the_type_not_the_name(self):
        up = self.upload({"scan.jpg": PNG})
        j = self.save([self.letter(up, "scan.jpg")])
        ((got, ext, _),) = self.stored(j["import_id"])
        self.assertEqual((got[:8], ext), (PNG[:8], "png"))

    def test_what_the_documents_page_refuses_is_refused_and_nothing_kept(self):
        end = "so it can't be added"
        for name, data, said, cheap in (
                ("cut.jpg", SCAN[:40], "cut.jpg is damaged or isn't a whole picture, " + end + ".", False),
                ("broken.pdf", b"%PDF-1.7\nnot one", "broken.pdf is damaged or isn't a whole PDF, " + end + ".", False),
                ("notes.pdf", b"fictional words", "notes.pdf isn't a PDF, a JPEG photo or a PNG picture, " + end + " as a document.", True),
                ("moving.png", GIF, "moving.png isn't a PDF, a JPEG photo or a PNG picture, " + end + " as a document.", True),
                ("locked.pdf", pdf("A locked fictional bill", "fictional-pass"),
                 "locked.pdf is protected by a password, so it can't be added: save a copy without the password and add that.", False),
                ("phone.jpg", HEIC, "phone.jpg is a HEIC or AVIF photo: save it as a JPEG and attach that.", True)):
            for item_of in (self.letter, self.receipt):
                with self.subTest(name=name, kind=item_of.__name__):
                    up = self.upload({name: data})
                    before, had = count(self.pid), self.ups()
                    why = "has a file that was refused: " + said[:-1]
                    checked = self.save([item_of(up, name)], save=False)["items"][0]
                    self.assertEqual(checked["fields"], {"upload": why} if cheap else {})
                    j = self.save([item_of(up, name)], 400)
                    self.assertEqual(j["items"][0]["fields"], {"upload": why})
                    self.assertIn(said[:-1], j["detail"])
                    self.assertEqual((count(self.pid), self.ups()), (before, had))

    def test_a_gif_by_name_is_refused_saying_what_to_attach(self):
        up = self.upload({"moving.gif": GIF})
        (got,) = self.save([self.letter(up, "moving.gif")], save=False)["items"]
        self.assertEqual(got["problems"], ["has a file Sanguity can't show (moving.gif): attach a PDF or a picture (PNG or JPEG)"])

    def test_checking_reads_no_whole_picture_or_pdf(self):
        up = self.upload({"photo.jpg": GPS_JPEG, "bill.pdf": pdf("A fictional bill")})
        with mock.patch.object(journal_photos, "strip", side_effect=AssertionError("stripped at a check")), \
                mock.patch.object(ocr, "pdf_count", side_effect=AssertionError("opened at a check")):
            j = self.save([self.letter(up, "photo.jpg"), self.receipt(up, "bill.pdf")], save=False)
        self.assertEqual([x["ok"] for x in j["items"]], [True, True])
        self.assertEqual(self.ups(), {up: ["photo.jpg", "bill.pdf"]})

    def test_one_file_refused_keeps_nothing_and_the_retry_leaves_no_orphan_after_undo(self):
        photo, bad = self.upload({"photo.jpg": GPS_JPEG}), self.upload({"cut.jpg": SCAN[:40]})
        self.save([self.letter(photo, "photo.jpg"), self.receipt(bad, "cut.jpg")], 400)
        self.assertEqual(self.ups(), {photo: ["photo.jpg"], bad: ["cut.jpg"]})
        good = self.upload({"receipt.jpg": GPS_JPEG})
        j = self.save([self.letter(photo, "photo.jpg"), self.receipt(good, "receipt.jpg")])
        self.assertEqual(sorted(n for ns in self.ups().values() for n in ns), ["cut.jpg", "photo.jpg", "receipt.jpg"])
        self.assertFalse({photo, good} & set(self.ups()))
        r = self.robin.post(f"/api/profiles/{self.pid}/imports/{j['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.ups(), {bad: ["cut.jpg"]})

    def test_delete_takes_the_stripped_copy_with_it(self):
        up = self.upload({"photo.jpg": GPS_JPEG})
        j = self.save([self.letter(up, "photo.jpg", "A fictional letter")])
        doc = self.db.execute("SELECT id FROM documents WHERE import_id=?", (j["import_id"],)).fetchone()["id"]
        r = self.robin.delete(f"/api/profiles/{self.pid}/documents/{doc}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.ups(), {})

    def test_the_other_files_of_the_upload_stay(self):
        up = self.upload({"photo.jpg": GPS_JPEG, "other.pdf": pdf("Another fictional letter")})
        self.save([self.letter(up, "photo.jpg")])
        self.assertEqual(sorted(self.ups().values()), [["other.pdf"], ["photo.jpg"]])
        self.assertEqual(self.ups()[up], ["other.pdf"])

    def test_a_record_left_out_as_a_duplicate_keeps_no_copy(self):
        first = self.upload({"photo.jpg": GPS_JPEG})
        self.save([self.letter(first, "photo.jpg")])
        (kept,) = self.ups()
        again = self.upload({"photo.jpg": GPS_JPEG})
        self.save([self.letter(again, "photo.jpg")], 400)   # everything here is in this profile already
        self.assertEqual(set(self.ups()), {kept, again})
        self.save([self.letter(again, "photo.jpg"), {"kind": "visit", "date": "2026-07-02", "title": "A fictional visit"}])
        self.assertEqual(set(self.ups()), {kept})   # the save that left it out takes the file sent, location and all
        third = self.upload({"photo.jpg": GPS_JPEG})   # and one that saves no import at all: a height alone
        self.save([self.letter(third, "photo.jpg"), {"kind": "height", "date": "2026-07-02", "height": "170"}])
        self.assertEqual(set(self.ups()), {kept})

    def test_a_file_a_document_is_stored_in_stays_where_it_is(self):   # stored before: left as it is
        up = self.upload({"photo.jpg": GPS_JPEG})
        keep, _ = prof.index_documents(self.db, self.pid, {"1": {"type": "file", "url": "x"}},
                                       lambda url: os.path.join(uploads.folder(self.pid, up),
                                                                uploads.ready_entries(self.db, self.pid, up)[0]["f"]))
        j = self.save([self.letter(up, "photo.jpg")])
        ((got, _, _),) = self.stored(j["import_id"])
        self.assertNotIn(b"GPS", got)
        self.assertEqual(self.ups()[up], ["photo.jpg"])
        self.assertEqual(len(self.ups()), 2)

    def elsewhere(self, do):
        """do(db) on a connection of its own, as another request would, from inside a save's check."""
        d = dbm.connect()
        try:
            do(d)
        finally:
            d.close()

    def during(self, module, name, do):
        """module.name patched to run do() once, before its first call goes on as it is."""
        real, ran = getattr(module, name), []

        def first(*args, **kw):
            if not ran:
                ran.append(1)
                do()
            return real(*args, **kw)
        return mock.patch.object(module, name, first)

    def test_an_upload_removed_while_its_file_is_checked_saves_nothing(self):
        gone = "has a file that isn't uploaded any more: choose it again"
        for name, data, module, fn in (("bill.pdf", pdf("A fictional bill"), ocr, "pdf_count"),
                                       ("photo.jpg", GPS_JPEG, journal_photos, "strip")):
            with self.subTest(name):
                up = self.upload({name: data})
                before = count(self.pid)
                remove = lambda: self.elsewhere(lambda d: uploads.discard(d, self.pid, up, asked=True))   # noqa: E731
                with self.during(module, fn, remove):
                    j = self.save([self.letter(up, name)], 409)
                self.assertEqual(j["items"][0]["fields"], {"upload": gone})
                self.assertEqual(j["detail"], f"Record 1 (document) {gone}. Nothing was saved.")
                self.assertEqual((count(self.pid), self.ups()), (before, {}))

    def test_a_second_save_of_the_same_photo_landing_first_leaves_one_record(self):
        up = self.upload({"photo.jpg": GPS_JPEG})
        items = [self.letter(up, "photo.jpg")]
        with self.during(journal_photos, "strip", lambda: self.save(items, keep_duplicates=True)):
            self.save(items, 409, keep_duplicates=True)
        self.assertEqual(count(self.pid)["imports"], 1)
        self.assertEqual(list(self.ups().values()), [["photo.jpg"]])

    def test_a_save_that_fails_after_the_copy_was_made_leaves_none(self):
        up = self.upload({"photo.jpg": GPS_JPEG})
        before = count(self.pid)
        with mock.patch.object(records, "store", side_effect=RuntimeError("fictional failure")):
            with self.assertRaises(RuntimeError):
                self.save([self.letter(up, "photo.jpg")])
        self.assertEqual((count(self.pid), self.ups()), (before, {up: ["photo.jpg"]}))

    def test_access_removed_while_a_file_is_checked_saves_nothing(self):
        first, second = self.upload({"photo.jpg": GPS_JPEG}), self.upload({"receipt.jpg": GPS_JPEG})
        real, calls = journal_photos.strip, []

        def strip(data):
            calls.append(1)
            if len(calls) == 2:   # the first one's copy is made
                self.elsewhere(lambda d: d.execute("DELETE FROM memberships WHERE profile_id=?", (self.pid,)))
            return real(data)
        with mock.patch.object(journal_photos, "strip", strip):
            self.save([self.letter(first, "photo.jpg"), self.receipt(second, "receipt.jpg")], 404)
        self.assertEqual(self.ups(), {first: ["photo.jpg"], second: ["receipt.jpg"]})

    def test_an_upload_an_import_read_or_an_export_put_back_keeps_its_file(self):
        for why, hold in (("a job", "INSERT INTO jobs(profile_id, upload_id, state, importer, created) VALUES(?, ?, 'done', 'csv', 0)"),
                          ("put back", "UPDATE uploads SET put_back=1 WHERE profile_id=? AND id=?")):
            with self.subTest(why):
                up = self.upload({"photo.jpg": GPS_JPEG})
                self.db.execute(hold, (self.pid, up))
                j = self.save([self.letter(up, "photo.jpg", f"A fictional letter, {why}")])
                ((got, _, _),) = self.stored(j["import_id"])
                self.assertNotIn(b"GPS", got)
                self.assertEqual(self.ups()[up], ["photo.jpg"])

    def test_an_upload_refusal_during_a_save_is_said_not_a_500(self):
        up = self.upload({"photo.jpg": GPS_JPEG})
        with mock.patch.object(uploads, "ready_in", side_effect=uploads.UploadError("This upload was discarded.", 409)):
            j = self.save([self.letter(up, "photo.jpg")], 409)
        self.assertEqual(j["detail"], "This upload was discarded.")
        self.assertEqual(self.ups(), {up: ["photo.jpg"]})

    def test_a_save_reads_the_documents_paths_once(self):
        ups = [self.upload({"photo.jpg": GPS_JPEG}) for _ in range(3)]
        stored = self.upload({"old.pdf": pdf("A fictional old letter")})
        self.save([self.letter(stored, "old.pdf", "An old fictional letter")])
        (path,) = [r["path"] for r in self.db.execute("SELECT path FROM documents WHERE profile_id=?", (self.pid,))]
        real, reads = crypto.dec, []

        def dec(value):
            reads.extend([1] if value == path else [])
            return real(value)
        items = [self.letter(u, "photo.jpg", f"A fictional letter {u}") for u in ups]
        with mock.patch.object(crypto, "dec", dec):
            self.save(items)
        once = len(reads)
        reads.clear()
        with mock.patch.object(crypto, "dec", dec):
            self.save([self.letter(self.upload({"photo.jpg": GPS_JPEG}), "photo.jpg", "One more")])
        self.assertEqual(once, len(reads))   # three photos read it as often as one


class ManualUnits(unittest.TestCase):
    """Unit questions when typing lab results in (needs-a-look 6, #1648, #1671)."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        try:
            cls.owner = accounts.create(db, "unitowner", password="harbour lantern pebble crow")[0]
            cls.viewer = accounts.create(db, "unitviewer", password="seventeen quiet orange kites")[0]
        finally:
            db.close()
        cls.c = cls._login("unitowner", "harbour lantern pebble crow")
        cls.vc = cls._login("unitviewer", "seventeen quiet orange kites")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def _login(name, pw):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": pw}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def _profile(self, label):
        db = dbm.connect()
        try:
            pid = prof.create_profile(db, f"{label} (fictional)", owner_id=self.owner)
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.viewer, pid))
            return pid
        finally:
            db.close()

    def _seed_labs(self, pid, labs):
        from server import records
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, {"events": [], "details": {}, "costs": [], "labs": labs}, "upload", fmt="csv")
        finally:
            db.close()

    def _post(self, pid, rows, save=True, units=None, keep_duplicates=False, c=None):
        body = {"rows": rows, "save": save, "keep_duplicates": keep_duplicates}
        if units is not None:
            body["units"] = units
        return (c or self.c).post(f"/api/profiles/{pid}/manual", json=body, headers=H)

    @staticmethod
    def _lab(name, unit, key, val, loinc=None):
        s = {"name": name, "key": key, "unit": unit, "panel": "", "n": 1,
             "pts": [["2025-03-04T09:00:00", val, None, None, "", str(val), "Lab A"]], "txt": []}
        if loinc:
            s["loinc"] = loinc
        return s

    def test_chart_mismatch_asked_and_exact_join_not_asked(self):
        pid = self._profile("Unit check")
        self._seed_labs(pid, [
            self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8"),
            self._lab("Hemoglobin", "g/dL", "loinc:718-7", 13.5, "718-7"),
        ])
        r = self._post(pid, [
            {"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"},
            {"date": "2026-03-10", "test": "Hemoglobin", "value": "135", "unit": "g/L"},
        ], save=False)
        self.assertEqual(r.status_code, 200, r.text)
        units = r.json()["units"]
        self.assertEqual(len(units), 1)
        u = units[0]
        self.assertEqual((u["kind"], u["test"], u["unit"], u["to_unit"], u["rows"], u["exact"], u["may_alias"]),
                         ("chart", "Vitamin D, 25-Hydroxy", "nmol/L", "ng/mL", [1], False, False))

    def test_save_without_choice_refused_naming_rows(self):
        pid = self._profile("Unit refuse")
        self._seed_labs(pid, [self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8")])
        rows = [{"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"}]
        before = count(pid)
        r = self._post(pid, rows, save=True)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("Row 1 needs a unit choice: Sanguity can't convert nmol/L to this test's ng/mL.", r.json()["detail"])
        self.assertIn("Nothing was saved.", r.json()["detail"])
        self.assertEqual(len(r.json()["units"]), 1)
        self.assertEqual(count(pid), before)
        # two rows in the same group
        rows2 = rows + [{"date": "2026-03-11", "test": "Vitamin D, 25-Hydroxy", "value": "80", "unit": "nmol/L"}]
        r2 = self._post(pid, rows2, save=True)
        self.assertEqual(r2.status_code, 400, r2.text)
        self.assertIn("Rows 1 and 2 need a unit choice:", r2.json()["detail"])
        self.assertEqual(count(pid), before)

    def test_apart_saves_remembers_marks_used_and_undo_rule(self):
        pid = self._profile("Unit apart")
        self._seed_labs(pid, [self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8")])
        row1 = [{"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"}]
        ref = self._post(pid, row1, save=False).json()["units"][0]["ref"]
        r = self._post(pid, row1, save=True, units={ref: {"choice": "apart"}})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        iid1 = j["import_id"]
        self.assertEqual(j.get("unit_choices"), 1)
        self.assertNotIn("unit_choices", j["counts"])
        self.assertIn("Vitamin D, 25-Hydroxy (nmol/L)", [s["name"] for s in whole(self.c, pid)["labs"]])
        db = dbm.connect()
        try:
            uc = db.execute("SELECT id, import_id, used FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()
            self.assertIsNotNone(uc)
            self.assertEqual((uc["import_id"], uc["used"]), (iid1, 0))
            log_row = db.execute("SELECT detail FROM activity WHERE action='import' AND profile_id=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
            self.assertEqual(json.loads(crypto.dec(log_row["detail"])).get("units"), 1)
        finally:
            db.close()
        # Undoing iid1 while unused forgets the choice so a fresh save asks again
        u_r = self.c.post(f"/api/profiles/{pid}/imports/{iid1}/undo", headers=H)
        self.assertEqual(u_r.status_code, 200, u_r.text)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        finally:
            db.close()
        # Save again, then a second save uses the remembered choice without asking
        ref = self._post(pid, row1, save=False).json()["units"][0]["ref"]
        iid1b = self._post(pid, row1, save=True, units={ref: {"choice": "apart"}}).json()["import_id"]
        row2 = [{"date": "2026-03-11", "test": "Vitamin D, 25-Hydroxy", "value": "82", "unit": "nmol/L"}]
        chk2 = self._post(pid, row2, save=False)
        self.assertEqual(chk2.json()["units"], [])
        r2 = self._post(pid, row2, save=True)
        self.assertEqual(r2.status_code, 200, r2.text)
        db = dbm.connect()
        try:
            uc2 = db.execute("SELECT used FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()
            self.assertGreater(uc2["used"], 0)
        finally:
            db.close()
        # Undoing iid1b now keeps the choice because row2 used it
        self.assertEqual(self.c.post(f"/api/profiles/{pid}/imports/{iid1b}/undo", headers=H).status_code, 200)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM unit_choices WHERE profile_id=?", (pid,)).fetchone()[0], 1)
        finally:
            db.close()

    def test_alias_and_other_choices_and_refusals(self):
        pid = self._profile("Unit alias")
        self._seed_labs(pid, [
            self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8"),
            self._lab("Vitamin B1", "nmol/L", "a:b1", 120),
            self._lab("Alpha marker", "U/L", "a:alpha", 25),
        ])
        # alias refused when may_alias is false (nmol/L vs ng/mL)
        vd = [{"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"}]
        ref_vd = self._post(pid, vd, save=False).json()["units"][0]["ref"]
        bad_alias = self._post(pid, vd, save=True, units={ref_vd: {"choice": "alias"}})
        self.assertEqual(bad_alias.status_code, 400, bad_alias.text)
        # other refused for an unoffered target
        bad_other = self._post(pid, vd, save=True, units={ref_vd: {"choice": "other", "target": "Hemoglobin"}})
        self.assertEqual(bad_other.status_code, 400, bad_other.text)
        # other works for offered target (Vitamin B1 in nmol/L), persists in labmaps, and Undo forgets it when unused
        ok_other = self._post(pid, vd, save=True, units={ref_vd: {"choice": "other", "target": "Vitamin B1"}})
        self.assertEqual(ok_other.status_code, 200, ok_other.text)
        iid_other = ok_other.json()["import_id"]
        self.assertIn("Vitamin B1", ok_other.json()["series"])
        db = dbm.connect()
        try:
            lm = db.execute("SELECT target, import_id FROM labmaps WHERE profile_id=? AND import_id=?", (pid, iid_other)).fetchone()
            self.assertIsNotNone(lm)
            self.assertEqual(crypto.dec(lm["target"]), "Vitamin B1")
        finally:
            db.close()
        self.assertEqual(self.c.post(f"/api/profiles/{pid}/imports/{iid_other}/undo", headers=H).status_code, 200)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM labmaps WHERE profile_id=? AND import_id=?", (pid, iid_other)).fetchone()[0], 0)
        finally:
            db.close()
        # alias works when may_alias is true (enzyme units vs U/L)
        al = [{"date": "2026-03-12", "test": "Alpha marker", "value": "30", "unit": "enzyme units"}]
        u_al = self._post(pid, al, save=False).json()["units"][0]
        self.assertTrue(u_al["may_alias"])
        ok_alias = self._post(pid, al, save=True, units={u_al["ref"]: {"choice": "alias"}})
        self.assertEqual(ok_alias.status_code, 200, ok_alias.text)
        alpha_s = [s for s in whole(self.c, pid)["labs"] if s["unit"] == "enzyme units"][0]
        self.assertEqual(alpha_s["join"], ["U/L", 1.0])

    def test_within_one_save_split_exact_and_non_exact(self):
        pid = self._profile("Unit split")
        # exact pair in one save (g/dL + g/L Hemoglobin)
        hb_rows = [
            {"date": "2026-03-10", "test": "Hemoglobin", "value": "13.5", "unit": "g/dL"},
            {"date": "2026-03-11", "test": "Hemoglobin", "value": "132", "unit": "g/L"},
        ]
        u_hb = self._post(pid, hb_rows, save=False).json()["units"]
        self.assertEqual(len(u_hb), 1)
        self.assertEqual((u_hb[0]["kind"], u_hb[0]["exact"], u_hb[0]["rows"]), ("split", True, [2]))
        self.assertEqual(self._post(pid, hb_rows, save=True).status_code, 400)
        ok_hb = self._post(pid, hb_rows, save=True, units={u_hb[0]["ref"]: {"choice": "together"}})
        self.assertEqual(ok_hb.status_code, 200, ok_hb.text)
        self.assertEqual(sorted(ok_hb.json()["series"]), ["Hemoglobin", "Hemoglobin"])
        keys_hb = {s["unit"]: s["key"] for s in whole(self.c, pid)["labs"] if s["name"] == "Hemoglobin"}
        self.assertEqual(keys_hb["g/L"], "csv:hemoglobin (g/l)|g/L")
        # non-exact pair in one save offers all 3 choices
        self._seed_labs(pid, [self._lab("Gamma marker", "baz/x", "a:gamma", 10)])
        beta_rows = [
            {"date": "2026-03-10", "test": "Beta marker", "value": "5", "unit": "mg/dL"},
            {"date": "2026-03-11", "test": "Beta marker", "value": "6", "unit": "baz/x"},
        ]
        u_beta = self._post(pid, beta_rows, save=False).json()["units"]
        self.assertEqual(len(u_beta), 1)
        self.assertEqual((u_beta[0]["kind"], u_beta[0]["exact"], u_beta[0]["may_alias"]), ("split", False, True))
        self.assertIn("Gamma marker", [t["name"] for t in u_beta[0]["targets"]])
        ok_beta = self._post(pid, beta_rows, save=True, units={u_beta[0]["ref"]: {"choice": "apart"}})
        self.assertEqual(ok_beta.status_code, 200, ok_beta.text)
        self.assertIn("Beta marker (baz/x)", ok_beta.json()["series"])

    def test_a_split_kept_apart_is_remembered(self):   # (review of 2026-12-21, I1)
        pid = self._profile("Unit apart twice")
        rows = lambda m: [{"date": f"2026-0{m}-10", "test": "Hemoglobin", "value": "13.5", "unit": "g/dL"},   # noqa: E731
                          {"date": f"2026-0{m}-11", "test": "Hemoglobin", "value": "132", "unit": "g/L"}]
        u = self._post(pid, rows(3), save=False).json()["units"][0]
        first = self._post(pid, rows(3), units={u["ref"]: {"choice": "apart", "key": u["key"]}})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self._post(pid, rows(4), save=False).json()["units"], [])
        self.assertEqual(self._post(pid, rows(4)).status_code, 200)
        labs = whole(self.c, pid)["labs"]
        self.assertEqual({n: sorted(p[1] for s in labs if s["name"] == n for p in s["pts"]) for n in {s["name"] for s in labs}},
                         {"Hemoglobin": [13.5, 13.5], "Hemoglobin (g/l)": [132, 132]})
        self.assertFalse([s for s in labs if s.get("join")])
        # used by the second save, so the first's Undo keeps it
        self.assertEqual(self.c.post(f"/api/profiles/{pid}/imports/{first.json()['import_id']}/undo", headers=H).status_code, 200)
        self.assertEqual(self._post(pid, rows(5), save=False).json()["units"], [])

    def test_two_units_with_no_conversion_are_asked_about(self):   # (review of 2026-12-21, I2; design 5.3)
        pid = self._profile("Unit no conversion")
        rows = [{"date": "2026-03-10", "test": "Fictin", "value": "30", "unit": "ng/mL"},
                {"date": "2026-03-11", "test": "Fictin", "value": "75", "unit": "nmol/L"}]
        got = self._post(pid, rows, save=False).json()["units"]
        self.assertEqual([(u["kind"], u["exact"], u["may_alias"], u["targets"], u["rows"], u["apart"]) for u in got],
                         [("split", False, False, [], [2], "Fictin (nmol/l)")])
        r = self._post(pid, rows)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Row 2 needs a unit choice: Fictin is in nmol/L and ng/mL, and Sanguity "
                                                                  "can't convert between them. Nothing was saved."))
        u = got[0]
        self.assertEqual(self._post(pid, rows, units={u["ref"]: {"choice": "apart", "key": u["key"]}}).status_code, 200)
        self.assertEqual(sorted(s["name"] for s in whole(self.c, pid)["labs"]), ["Fictin", "Fictin (nmol/l)"])
        self.assertEqual(self._post(pid, [{**x, "date": x["date"].replace("-03-", "-04-")} for x in rows], save=False).json()["units"], [])

    def test_together_is_sure_only_where_nothing_tells_them_apart(self):   # (owner, 2026-12-21: an import's rule)
        """Typed rows name no panel and no code: two of them are one test in two units; beside a chart whose results came
        under a panel, one side names none, so nothing is picked."""
        rows = [{"date": "2026-03-10", "test": "Protein", "value": "71", "unit": "g/L"}, {"date": "2026-03-11", "test": "Protein", "value": "72", "unit": "g/L"},
                {"date": "2026-03-12", "test": "Protein", "value": "7.3", "unit": "g/dL"}]
        ask = lambda pid, rs: [(u["kind"], u["exact"], u["sure"], u.get("same"), u.get("panels"), u.get("cased"))  # noqa: E731
                               for u in self._post(pid, rs, save=False).json()["units"]]
        pid = self._profile("Unit sure")
        self.assertEqual(ask(pid, rows), [("split", True, True, None, None, None)])
        self._seed_labs(pid, [self._lab("Protein", "g/dL", "a:protein", 7.0)])
        self.assertEqual(ask(pid, rows), [("split", True, True, "profile", None, None)])
        pid = self._profile("Unit not sure")
        self._seed_labs(pid, [{**self._lab("Protein", "g/dL", "a:protein", 7.0), "panel": "Chemistry"}])
        self.assertEqual(ask(pid, rows), [("split", True, False, "profile", ["", "Chemistry"], None)])
        r = self._post(pid, rows)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Row 3 needs a unit choice: this profile charts Protein in g/dL. Nothing was saved."))
        cased = [{"date": "2026-03-10", "test": "PROTEIN", "value": "71", "unit": "g/L"}]
        self.assertEqual(ask(pid, cased), [("chart", True, False, None, ["", "Chemistry"], True)])
        r = self._post(pid, cased)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Row 1 needs a unit choice: this profile charts Protein in g/dL. Nothing was saved."))
        u = r.json()["units"][0]
        self.assertEqual(self._post(pid, cased, units={u["ref"]: {"choice": "together", "key": u["key"]}}).status_code, 200)
        self.assertEqual({s["name"] for s in whole(self.c, pid)["labs"]}, {"Protein"})

    def test_skipped_duplicate_does_not_block_other_row(self):
        pid = self._profile("Unit dup skip")
        self._seed_labs(pid, [self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8")])
        dup_row = {"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"}
        ref = self._post(pid, [dup_row], save=False).json()["units"][0]["ref"]
        self.assertEqual(self._post(pid, [dup_row], save=True, units={ref: {"choice": "apart"}}).status_code, 200)
        # remove the unit_choice so row 1 would ask again if it weren't skipped as a duplicate
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                db.execute("DELETE FROM unit_choices WHERE profile_id=?", (pid,))
        finally:
            db.close()
        r = self._post(pid, [dup_row, {"date": "2026-03-12", "test": "Sodium", "value": "140", "unit": "mmol/L"}],
                       save=True, keep_duplicates=False)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["skipped"], 1)
        self.assertEqual(r.json()["series"], ["Sodium, Blood"])

    def test_kept_as_reported_alias_keeps_row_numbers(self):
        """Regression: _row_series must run inside common.as_reported(kept) so remembered aliases keep their row numbers."""
        from server import labmap
        pid = self._profile("Unit kept alias")
        self._seed_labs(pid, [self._lab("HGB", "g/dL", "csv:hgb|g/dL", 13.5)])
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked, profile_id)
                              VALUES(?, 'manual', ?, NULL, ?, 'unitowner', ?, ?, ?)""",
                           (labmap.lookup("manual", "HGB", "g/dL", "", pid),
                            crypto.enc(json.dumps({"name": "HGB", "unit": "g/dL", "loinc": ""})),
                            self.owner, dbm.now(), dbm.now(), pid))
        finally:
            db.close()
        rows = [{"date": "2026-03-10", "test": "HGB", "value": "135", "unit": "U/L"}]
        r = self._post(pid, rows, save=False)
        self.assertEqual(r.status_code, 200, r.text)
        units = r.json()["units"]
        self.assertEqual(len(units), 1)
        self.assertEqual((units[0]["test"], units[0]["rows"]), ("HGB", [1]))
        r_refuse = self._post(pid, rows, save=True)
        self.assertEqual(r_refuse.status_code, 400, r_refuse.text)
        self.assertIn("Row 1 needs a unit choice:", r_refuse.json()["detail"])

    def test_malformed_units_and_stale_key_refused(self):
        pid = self._profile("Unit malformed")
        self._seed_labs(pid, [self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8")])
        rows = [{"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"}]
        u = self._post(pid, rows, save=False).json()["units"][0]
        # non-dict pick value -> 422
        self.assertEqual(self._post(pid, rows, save=True, units={u["ref"]: "apart"}).status_code, 422)
        # non-string target -> 422
        self.assertEqual(self._post(pid, rows, save=True, units={u["ref"]: {"choice": "other", "target": 123}}).status_code, 422)
        # ref key too long -> 400
        self.assertEqual(self._post(pid, rows, save=True, units={"u:" + "1" * 25: {"choice": "apart"}}).status_code, 400)
        # lone surrogate in units key/target -> 400 (raw JSON body)
        raw = '{"rows":[{"date":"2026-03-10","test":"Vitamin D, 25-Hydroxy","value":"75","unit":"nmol/L"}],"units":{"' + u["ref"] + '":{"choice":"other","target":"\\ud800"}},"save":true}'
        self.assertEqual(self.c.post(f"/api/profiles/{pid}/manual", content=raw, headers={**H, "Content-Type": "application/json"}).status_code, 400)
        # mismatched question identity key -> 409 with refreshed units
        r_stale = self._post(pid, rows, save=True, units={u["ref"]: {"choice": "apart", "key": "0" * 16}})
        self.assertEqual(r_stale.status_code, 409, r_stale.text)
        self.assertEqual(r_stale.json()["units"][0]["key"], u["key"])
        # matching key succeeds
        r_ok = self._post(pid, rows, save=True, units={u["ref"]: {"choice": "apart", "key": u["key"]}})
        self.assertEqual(r_ok.status_code, 200, r_ok.text)

    def test_viewer_403_and_concurrency_409(self):
        pid = self._profile("Unit race")
        self._seed_labs(pid, [self._lab("Vitamin D, 25-Hydroxy", "ng/mL", "loinc:62292-8", 30, "62292-8")])
        rows = [{"date": "2026-03-10", "test": "Vitamin D, 25-Hydroxy", "value": "75", "unit": "nmol/L"}]
        self.assertEqual(self._post(pid, rows, save=False, c=self.vc).status_code, 403)
        self.assertEqual(self._post(pid, rows, save=True, c=self.vc).status_code, 403)
        u = self._post(pid, rows, save=False).json()["units"][0]
        from server import records, routes_manual, unitchoices
        real_unit_plan = routes_manual._unit_plan
        # 1) concurrent unit_choice write -> 409
        calls = [0]

        def raced_choice(db, p, lab):
            calls[0] += 1
            if calls[0] == 2:
                unitchoices.write(db, p, {"id": self.owner, "username": "unitowner"}, "Vitamin D, 25-Hydroxy", "62292-8", "nmol/L", "apart", "ng/mL")
            return real_unit_plan(db, p, lab)

        routes_manual._unit_plan = raced_choice
        try:
            r = self._post(pid, rows, save=True, units={u["ref"]: {"choice": "apart", "key": u["key"]}})
        finally:
            routes_manual._unit_plan = real_unit_plan
        self.assertEqual(r.status_code, 409, r.text)
        # 2) concurrent records.store adding a new offered target -> 409
        calls2 = [0]

        def raced_store(db, p, lab):
            calls2[0] += 1
            if calls2[0] == 2:
                records.store(db, p, {"events": [], "details": {}, "costs": [], "labs": [
                    self._lab("Vitamin B1", "nmol/L", "a:b1", 120)
                ]}, "upload", fmt="csv")
            return real_unit_plan(db, p, lab)

        routes_manual._unit_plan = raced_store
        try:
            r2 = self._post(pid, rows, save=True, units={u["ref"]: {"choice": "apart", "key": u["key"]}})
        finally:
            routes_manual._unit_plan = real_unit_plan
        self.assertEqual(r2.status_code, 409, r2.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
