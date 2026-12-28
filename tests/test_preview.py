#!/usr/bin/env python3
"""Previewing an import before it's saved (#22) and the stable source keys it matches on (#89): re-uploading the
same export shows everything as duplicates and saving it adds nothing (C-CDA, FHIR, CSV and a Sanguity export); an
overlapping export adds only what's new; a duplicate can be kept anyway; a trimmed lab day still holds together;
cancelling leaves no rows, no preview file and no upload; roles and CSRF; key hashes backfilled at start-up; the
preview encrypted on disk; and every importer's keys unique and stable whatever order the files come in.

Fictional data only.

  python3 tests/test_preview.py
"""
import copy, io, json, os, re, shutil, sys, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-preview-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

import logging   # noqa: E402

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, crossmatch, crypto, csvmap, db as dbm, importers as reg, jobs, main, preview, problems, profiles as prof, ranges, records, settings, summary, uploads   # noqa: E402
from server.importers import common   # noqa: E402
from server.importers._claims import hkey   # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tests"))
import visit_records as V   # noqa: E402
import ranges_matrix as M   # noqa: E402  (#752's matrix: RESENT, #869)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "ash": "copper meadow lantern drift",
      "lee": "maple tunnel brisk saddle"}
FIX = os.path.join(ROOT, "tests", "fixtures", "importers")
CASES = {"ccda": "ccda/maple-grove-ccd", "fhir": "fhir/bundle", "csv": "csv/us_comma", "sanguity": "sanguity/export"}

CSV_HEAD = "Date,Test,Result,Units,Reference Range,Flag,Panel\n"
MARCH = ("03/14/2025,Hemoglobin,12.9,g/dL,13.5 - 17.5,L,CBC\n"
         "03/14/2025,LDL Cholesterol,131,mg/dL,<100,,Lipid Panel\n")
APRIL = ("04/02/2025,Hemoglobin,13.8,g/dL,13.5 - 17.5,,CBC\n"
         "04/02/2025,Ferritin,85,ng/mL,30-400,,\n")


def lab(oid, v, at=None, t="2026-03-05T09:00:00-05:00", name="Potassium", code="2823-3", **more):
    """A made-up FHIR lab result; at: when its source last changed it."""
    return {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
            "valueQuantity": {"value": v, "unit": "mmol/L"}, **({"meta": {"lastUpdated": at}} if at else {}), **more}


def portal(*resources):
    """A made-up portal's FHIR file of them."""
    return {"portal.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
        {"fullUrl": f"https://portal.example/fhir/{r['resourceType']}/{r['id']}", "resource": r} for r in resources]})}


def client():
    return TestClient(main.app, base_url="http://testserver")


def count(pid):
    db = dbm.connect()
    try:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
                for t in ("imports", "events", "series", "results", "documents")}
    finally:
        db.close()


def assembled(pid):
    db = dbm.connect()
    try:
        return records.assemble(db, pid)
    finally:
        db.close()


def rowless(data):
    """What's wrong with the records' lab days (crossmatch.lab_faults, the one check of what every lab day keeps to,
    #878): a lab result, a text result too, with no row of its own in a lab day (#868), or its row in two; a lab day
    listing an event that isn't there, titled or listing tests for other than what it holds (#889), or counting other
    results in its badge than its drawer shows. [] where none. data: the records as assembled, every record's details
    with them."""
    return crossmatch.lab_faults(data)


def folder_files(path):
    out = {}
    for d, _, names in os.walk(path):
        for n in names:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, path).replace(os.sep, "/")] = f.read()
    return out


class Preview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()
        db = dbm.connect()
        cls.uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=cls.uids["robin"])
        for name, role in (("kim", "viewer"), ("ash", "editor")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uids[name], cls.pid, role))
        db.close()
        cls.robin, cls.kim, cls.ash, cls.lee = (cls.login(n) for n in ("robin", "kim", "ash", "lee"))

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def profile(self, name):
        db = dbm.connect()
        try:
            return prof.create_profile(db, f"{name} (fictional)", owner_id=self.uids["robin"])
        finally:
            db.close()

    def upload(self, pid, files):
        db = dbm.connect()
        try:
            up = uploads.create(db, pid, None)
            for rel, data in files.items():
                uploads.add_file(db, pid, up, rel, io.BytesIO(data if isinstance(data, bytes) else data.encode()))
            uploads.finish(db, pid, up)
            return up
        finally:
            db.close()

    def previewed(self, pid, files):
        """Upload files and wait for the job's preview: (job, upload id)."""
        up = self.upload(pid, files)
        r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return self.until(pid, r.json()["id"], ("preview", "failed")), up

    def until(self, pid, jid, states, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{pid}/jobs/{jid}").json()
            if j["state"] in states:
                return j
            time.sleep(0.05)
        self.fail(f"job {jid} never reached {states}: {j}")

    def chosen(self, pid, j):
        """(#1164) A file that waits for a choice (a payments export's lists) gets one, everything it offered, as a
        person would choose before saving; any other preview is returned as it is."""
        if not j.get("choices") or j.get("choice"):
            return j
        pick = {x["key"]: [i["name"] for i in x.get("items", [])] for x in j["choices"]["lists"]}
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/reread", json={"choose": pick}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        end = time.time() + 30
        while time.time() < end:
            j = self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()
            if j["state"] == "preview" and j.get("choice"):
                return j
            time.sleep(0.1)
        self.fail(f"no choice read in 30 s: {j}")

    def save(self, pid, j, keep=None, c=None):
        r = (c or self.robin).post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={"keep": keep or []}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        return self.until(pid, j["id"], ("done", "failed", "discarded"))

    def test_undo_says_what_a_later_file_had_too(self):
        """An import's records that a later import's file had too, left out of it as here already, go with the first
        one's Undo: Import history says how many, and that file imported again brings them back."""
        pid = self.profile("twice")
        visit = {"resourceType": "Encounter", "id": "v1", "status": "finished", "class": {"code": "AMB"}, "type": [{"text": "Office visit"}],
                 "period": {"start": "2026-03-05T09:00:00-05:00"}}
        a = portal(lab("k", 4.1), lab("s", 139, name="Sodium", code="2951-2"), visit)
        b = portal(lab("k", 4.1), lab("s", 139, name="Sodium", code="2951-2"), visit, lab("k2", 4.4, t="2026-04-05T09:00:00-04:00"))
        first = self.save(pid, self.previewed(pid, a)[0])["import_id"]
        imports = lambda: {e["id"]: e for e in self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"] if e["state"] == "active"}   # noqa: E731
        self.assertNotIn("also", imports()[first])
        done = self.save(pid, self.previewed(pid, b)[0])
        self.assertNotIn("held_by", json.dumps(done))
        now = imports()
        self.assertEqual(now[first].get("also"), {"results": 2, "records": 1})
        self.assertNotIn("also", now[done["import_id"]])
        r = self.robin.post(f"/api/profiles/{pid}/imports/{first}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(count(pid)["results"], 1)
        self.assertNotIn("also", imports()[done["import_id"]])
        self.assertEqual(self.save(pid, self.previewed(pid, b)[0])["state"], "done")
        self.assertEqual(count(pid)["results"], 3)

    def test_an_amount_read_otherwise_before_is_corrected_in_place(self):
        """A claim with no claim number, and a payment, saved when "1.250" beside decimal commas was read as 1.25: their
        file again, then one that overlaps it, finds each by its key, corrects its amounts and adds nothing twice; Undo
        puts them back. The file that saves them says 1,25, which makes the key and the amounts they had."""
        claims = "Date of service;Provider;Description;Billed;Plan paid;You owe;Status\n{}"
        june = "2026-06-02;Harbor Lab;Panel;1.250,00;{};250,00;Processed\n2026-06-09;Harbor Surgery;Knee;{};{};{};Processed\n"
        pays = "Date;Payee;Amount;Memo\n{}"
        paid = "2026-06-03;Harbor Clinic;12,50;Visit 123456789012\n2026-06-04;Harbor Clinic;{};Visit 123456789012\n"
        for name, before, now, more, read, was, right in (
                ("claims", claims.format(june.format("1,00", "8,40", "6,00", "2,40")), claims.format(june.format("1.000", "8.400", "6.000", "2.400")),
                 "2026-07-01;Harbor Lab;Panel;80,00;60,00;20,00;Processed\n",
                 lambda d: sorted((c["billed"], c["paid"], c["owe"]) for c in d["costs"]),
                 [(8.4, 6.0, 2.4), (1250.0, 1.0, 250.0)], [(1250.0, 1000.0, 250.0), (8400.0, 6000.0, 2400.0)]),
                ("payments", pays.format(paid.format("1,25")), pays.format(paid.format("1.250")), "2026-07-01;Harbor Clinic;20,00;Visit\n",
                 lambda d: sorted(p["amount"] for p in d["outOfPocket"]["payments"]), [1.25, 12.5], [12.5, 1250.0])):
            with self.subTest(name):
                pid = self.profile(name)
                here = lambda: read(self.robin.get(f"/api/profiles/{pid}/data").json())   # noqa: B023, E731
                first = self.save(pid, self.previewed(pid, {"june.csv": before})[0])["import_id"]
                if name == "payments":   # (as 0.3 kept a memo and made its key: the importer runs in a process of its own)
                    with dbm.connect() as db:
                        meta = records._dec(db.execute("SELECT meta FROM imports WHERE id=?", (first,)).fetchone()["meta"])
                        for p in meta["outOfPocket"]["payments"]:
                            p["memo"] = "Visit 123456789012"
                            p["key"] = hkey("payments-csv", p["d"], p["payee"], f"{p['amount']:.2f}", p["account"], p["memo"])
                        db.execute("UPDATE imports SET meta=? WHERE id=?", (records._enc(meta), first))
                        records._bump(db, pid)
                self.assertEqual(here(), was)
                j, _ = self.previewed(pid, {"june.csv": now})
                changed = j["duplicates"]["changed"]
                self.assertEqual(changed["n"], len(was) - (name == "payments"), changed)
                self.assertTrue(all("Harbor" in x["title"] or x["title"] in ("Panel", "Knee") for x in changed["items"]), changed)
                done = self.save(pid, j)
                self.assertEqual(here(), right)
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H).status_code, 200)
                self.assertEqual(here(), was)
                self.save(pid, self.previewed(pid, {"both.csv": now + more})[0])
                self.assertEqual(len(here()), len(right) + 1)
                self.assertEqual([x for x in here() if x in right], right)
                j, _ = self.previewed(pid, {"both.csv": now + more})
                self.assertEqual((j["duplicates"]["changed"]["n"], j["new"]), (0, False), "and once corrected, it's here as it is")
                self.assertNotIn("reread", self.robin.get(f"/api/profiles/{pid}/data").text)

    def test_an_older_file_corrects_only_amounts_read_otherwise_before(self):
        """A claim with no claim number, or a payment, saved with 8.400 read as 8.40: an older file that corrects it leaves
        the rest as the newer one said (its status, denied, its deductible), and changes nothing the next time. A voided
        claim stays at $0, and a voided row corrects nothing."""
        head = "Date of service;Provider;Description;Billed;Plan paid;You owe;Deductible;Status\n2026-06-01;Harbor Lab;Panel;1,50;1,00;0,50;0,50;Processed\n"
        row = "2026-06-09;Harbor Surgery;Knee;{};0,00;{};{};{}\n"
        old, new = ("8,40", "2,40"), ("8.400", "2.400")
        for name, first, then, right in (
                ("denied here", (*old, "1,20", "Denied"), (*new, "0,00", "Pending"), (8400.0, 2400.0, 1.2, "Denied")),
                ("its deductible too", (*old, "1,20", "Denied"), (*new, "1.200", "Pending"), (8400.0, 2400.0, 1200.0, "Denied")),
                ("right already", (*new, "1.200", "Denied"), (*new, "0,00", "Pending"), (8400.0, 2400.0, 1200.0, "Denied")),
                ("voided here", (*old, "1,20", "Voided"), (*new, "1.200", "Processed"), (0.0, 0.0, 0.0, "Voided")),
                ("voided in the file", (*old, "1,20", "Processed"), (*new, "1.200", "Voided"), (8.4, 2.4, 1.2, "Processed"))):
            with self.subTest(name):
                pid = self.profile(name)
                self.save(pid, self.previewed(pid, {"new.csv": head + row.format(*first)})[0])
                was = next(e for e in self.robin.get(f"/api/profiles/{pid}/data").json()["events"] if e["title"] == "Knee")
                for _ in range(2):   # (the same file again: nothing to change)
                    j, _ = self.previewed(pid, {"old.csv": head + row.format(*then)})
                    last = j["duplicates"]["changed"]["n"]
                    self.save(pid, j)
                data = self.robin.get(f"/api/profiles/{pid}/data").json()
                e, = (e for e in data["events"] if e["title"] == "Knee")
                c, = (c for c in data["costs"] if c["id"] == e["id"])
                self.assertEqual((c["billed"], c["owe"], c["ded"], c["status"]), right)
                d = self.robin.get(f"/api/profiles/{pid}/details?ids={e['id']}").json()["details"][str(e["id"])]
                self.assertEqual((d["billed"], d["owe"], d["deductible"], d["status"]), right)
                if right[0]:
                    self.assertEqual([x["billed"] for x in d["lines"]], [right[0]])
                self.assertEqual((e, last), (was, 0))
        pays = "Date;Payee;Amount;Category\n2026-06-03;Harbor Clinic;12,50;Dental\n2026-06-04;Harbor Clinic;{};{}\n"
        pid = self.profile("a payment's category")
        self.save(pid, self.previewed(pid, {"new.csv": pays.format("1,25", "Dental")})[0])
        here = lambda: sorted(self.robin.get(f"/api/profiles/{pid}/data").json()["outOfPocket"]["payments"], key=lambda p: p["d"])[-1]   # noqa: E731
        was = here()
        self.save(pid, self.previewed(pid, {"old.csv": pays.format("1.250", "Pharmacy")})[0])
        self.assertEqual(here(), {**was, "amount": 1250.0})

    def test_a_voided_claim_saved_with_its_amounts_is_left_as_it_is(self):
        """An earlier release saved a voided claim with its amounts, 8.400 read as 8.40: an older file that has it live
        corrects none of them, so its share never goes up."""
        text = "Date of service;Provider;Description;Billed;Plan paid;You owe;Status\n2026-06-01;Harbor Lab;Panel;1,50;1,00;0,50;Processed\n2026-06-09;Harbor Surgery;Knee;{}\n"
        pid = self.profile("voided with its amounts")
        self.save(pid, self.previewed(pid, {"new.csv": text.format("8,40;6,00;2,40;Processed")})[0])
        with dbm.connect() as db:   # (the importer runs in a process of its own: what it saved then is written here)
            for r in db.execute("SELECT id, detail, cost FROM events WHERE profile_id=?", (pid,)).fetchall():
                d, c = records._dec(r["detail"]), records._dec(r["cost"])
                if c["billed"] == 8.4:
                    db.execute("UPDATE events SET detail=?, cost=? WHERE id=?", (*(records._enc({**x, "status": "Voided"}) for x in (d, c)), r["id"]))
            records._bump(db, pid)
        costs = lambda: sorted((c["billed"], c["paid"], c["owe"], c["status"]) for c in self.robin.get(f"/api/profiles/{pid}/data").json()["costs"])   # noqa: E731
        was = costs()
        self.assertEqual(was[1], (8.4, 6.0, 2.4, "Voided"))
        j, _ = self.previewed(pid, {"old.csv": text.format("8.400;6.000;2.400;Processed")})
        self.assertEqual((j["duplicates"]["changed"]["n"], j["new"]), (0, False))
        self.save(pid, j)
        self.assertEqual(costs(), was)

    def test_undo_counts_every_kind_a_later_file_had_too(self):
        """Allergies, problems, text results, and records the later file updated in place are counted too."""
        cond = {"resourceType": "Condition", "id": "c", "code": {"text": "Asthma"}, "onsetDateTime": "2026-01-02"}
        allergy = {"resourceType": "AllergyIntolerance", "id": "al", "code": {"text": "Penicillin"}, "recordedDate": "2026-01-03"}
        med = lambda status, at: {"resourceType": "MedicationRequest", "id": "m", "status": status, "authoredOn": "2026-03-04",   # noqa: E731
                                  "medicationCodeableConcept": {"text": "Exampril"}, "meta": {"lastUpdated": at}}
        strep = {k: v for k, v in lab("s", 1, name="Strep A", code="6558-7").items() if k != "valueQuantity"} | {"valueString": "Positive"}
        a = [cond, allergy, strep, lab("k", 4.1, "2026-03-05T20:00:00Z"), med("active", "2026-03-05T20:00:00Z")]
        b = [cond, allergy, strep, lab("k", 6.2, "2026-06-05T20:00:00Z"), med("stopped", "2026-06-05T20:00:00Z"), lab("z", 4.4, t="2026-05-05T09:00:00Z")]
        for first, then in ((a, b), (b, a)):
            pid = self.profile("every kind")
            one = self.save(pid, self.previewed(pid, portal(*first))[0])["import_id"]
            self.save(pid, self.previewed(pid, portal(*then, lab("y", 4.6, t="2026-05-15T09:00:00Z")))[0])
            got = {e["id"]: e.get("also") for e in self.robin.get(f"/api/profiles/{pid}/imports").json()["imports"]}[one]
            self.assertEqual(got, {"allergies": 1, "results": 2, "problems": 1, "records": 1})

    # ---------------------------------------------------------------- #22's done-when

    def test_same_export_again_is_all_duplicates(self):
        for name, rel in CASES.items():
            with self.subTest(name):
                pid = self.profile(name)
                files = folder_files(os.path.join(FIX, rel))
                first, _ = self.previewed(pid, files)
                self.assertEqual((first["state"], first["importer"]), ("preview", name), first)
                self.assertEqual(count(pid)["events"], 0)   # nothing saved by a preview
                self.assertEqual(first["duplicates"]["events"] + first["duplicates"]["results"], 0)
                self.assertTrue(first["new"])
                self.assertGreater(first["counts"]["events"], 0)
                self.assertRegex(first["range"]["from"], r"^\d{4}-\d{2}-\d{2}$")
                done = self.save(pid, first)
                self.assertEqual(done["state"], "done", done)
                after = count(pid)
                data = self.robin.get(f"/api/profiles/{pid}/data").json()

                again, _ = self.previewed(pid, files)
                self.assertEqual(again["state"], "preview", again)
                self.assertFalse(again["new"], again)
                self.assertEqual(again["counts"]["events"], 0, again["counts"])
                self.assertEqual(again["counts"]["results"], 0)
                self.assertEqual(again["duplicates"]["events"], first["counts"]["events"])
                self.assertEqual(again["duplicates"]["results"], first["counts"]["results"])
                self.assertEqual(again["range"], first["range"])
                self.assertTrue(again["duplicates"]["items"])
                self.assertTrue(all(i["ref"] is None or i["ref"][:2] in ("e:", "s:") for i in again["duplicates"]["items"]))   # (None: a list's entry, #497)
                done = self.save(pid, again)   # nothing new: cancelled, its upload removed (#547)
                self.assertEqual((done["state"], done["message"]), ("discarded", jobs.NOTHING_NEW), done)
                self.assertIsNone(done["import_id"])
                self.assertEqual(count(pid), after)   # saving added nothing
                self.assertEqual(self.robin.get(f"/api/profiles/{pid}/data").json(), data)
                self.assertFalse(os.path.exists(uploads.folder(pid, again["upload_id"])))

    def test_immunizations_allergies_and_appointments_listed_and_found_again(self):   # #179
        pid = self.profile("portal-everything")
        files = folder_files(os.path.join(FIX, "fhir", "portal-everything"))
        first, _ = self.previewed(pid, files)
        c = first["counts"]
        self.assertEqual((c["kinds"]["immunization"], c["kinds"]["rx"], c["kinds"]["imaging"], c["allergies"], c["upcoming"]), (2, 1, 2, 2, 1), c)
        self.assertNotIn("problems", c)   # only allergies: no other problem
        self.assertEqual(self.save(pid, first)["state"], "done")
        data = self.robin.get(f"/api/profiles/{pid}/data").json()
        self.assertEqual(sorted(e["title"] for e in data["events"] if e["k"] == "immunization"), ["Hepatitis B vaccine", "Influenza vaccine"])
        self.assertEqual(sorted(p["substance"] for p in data["problems"]), ["Peanuts", "Penicillin G"])
        again, _ = self.previewed(pid, files)   # the same export again: nothing new, by source key
        self.assertFalse(again["new"], again)
        self.assertEqual((again["counts"]["events"], again["duplicates"]["kinds"]["immunization"], again["duplicates"]["other"]),
                         (0, 2, 3), again)   # the two allergies and the appointment, by key
        self.assertNotIn("allergies", again["counts"])

    def test_an_overlapping_export_adds_only_whats_new(self):
        pid = self.profile("Overlap")
        j, _ = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH})
        self.save(pid, j)
        before = count(pid)
        j, _ = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH + APRIL})
        self.assertTrue(j["new"])
        self.assertEqual(j["duplicates"]["results"], 2)
        self.assertEqual(j["counts"]["results"], 2)
        self.assertEqual(j["counts"]["kinds"].get("lab"), 1)   # April's draw; March's is there already
        self.assertEqual(j["range"], {"from": "2025-03-14", "to": "2025-04-02"})
        self.assertEqual(self.save(pid, j)["state"], "done")
        after = count(pid)
        self.assertEqual(after["results"], before["results"] + 2)
        # the same as importing the whole export once
        fresh = self.profile("Whole")
        self.save(fresh, self.previewed(fresh, {"labs.csv": CSV_HEAD + MARCH + APRIL})[0])
        self.assertEqual(after["results"], count(fresh)["results"])
        self.assertEqual(after["events"], count(fresh)["events"])
        days = [e for e in self.robin.get(f"/api/profiles/{pid}/data").json()["events"] if e["k"] == "lab"]
        self.assertEqual(sorted(e["t"][:10] for e in days), ["2025-03-14", "2025-04-02"])

    def test_a_preview_left_open_is_read_again(self):   # #490: the same file saved meanwhile shows as already here
        pid = self.profile("Left open")
        files = {"labs.csv": CSV_HEAD + MARCH + APRIL}
        left, _ = self.previewed(pid, files)
        self.assertTrue(left["new"])
        self.assertEqual((left["counts"]["results"], left["duplicates"]["results"]), (4, 0))
        self.save(pid, self.previewed(pid, files)[0])   # the same file, uploaded again and saved
        listed = {j["id"]: j for j in self.robin.get(f"/api/profiles/{pid}/jobs", params={"state": "preview"}).json()}
        self.assertFalse(listed[left["id"]]["new"])   # read again for "Waiting for you"
        self.assertFalse(listed[left["id"]]["stale"])
        again = self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()
        self.assertEqual((again["state"], again["new"], again["counts"]["results"]), ("preview", False, 0), again)
        self.assertEqual((again["duplicates"]["results"], again["duplicates"]["kinds"]), (4, {"lab": 2}))
        self.assertEqual(again["range"], left["range"])
        # each duplicate series with the days of its results: the first and the last (#490)
        days = {i["title"]: (i["t"][:10], i.get("to", "")[:10] or None) for i in again["duplicates"]["items"] if i["kind"] == "results"}
        self.assertEqual(days["Hemoglobin"], ("2025-03-14", "2025-04-02"))
        self.assertEqual(days["Ferritin"], ("2025-04-02", None))
        done = self.save(pid, again)   # and saving it adds nothing, as confirm finds the duplicates again anyway
        self.assertEqual((done["state"], done["import_id"]), ("discarded", None), done)
        # read again only once the records change, and only the latest few when listed: the others say they're stale
        older = [self.previewed(pid, {"labs.csv": CSV_HEAD + f"05/0{n}/2025,Ferritin,9{n},ng/mL,30-400,,\n"})[0]["id"]
                 for n in range(1, jobs.FRESH + 2)]
        self.save(pid, self.previewed(pid, {"labs.csv": CSV_HEAD + "06/01/2025,Ferritin,70,ng/mL,30-400,,\n"})[0])
        listed = {j["id"]: j["stale"] for j in self.robin.get(f"/api/profiles/{pid}/jobs", params={"state": "preview"}).json()}
        self.assertEqual([listed[i] for i in older], [True] + [False] * jobs.FRESH)
        self.assertNotIn("stale", self.robin.get(f"/api/profiles/{pid}/jobs/{older[0]}").json())
        self.assertFalse(self.robin.get(f"/api/profiles/{pid}/jobs", params={"state": "preview"}).json()[-1]["stale"])

    def test_a_reopened_review_plans_its_lab_names_again(self):   # #497: a series the profile has by now isn't asked about
        pid = self.profile("Lab names again")
        files = {"labs.csv": CSV_HEAD + "03/14/2025,Zeta marker XQ,4.2,U/L,1 - 9,,\n"}
        left, _ = self.previewed(pid, files)
        self.assertEqual([e["name"] for e in left["labs"]], ["Zeta marker XQ"])
        self.save(pid, self.previewed(pid, files)[0])   # saved meanwhile, as a series of its own
        again = self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()
        self.assertEqual((again["new"], again["labs"], again["lab_targets"]), (False, [], []), again)
        # what confirm reads the choices against is planned again too, what was asked still asked, naming the series
        listed = json.loads(crypto.read_file(jobs.preview_path(pid, left["id"])))["labs"]["listed"]
        self.assertEqual([(e["ref"], e.get("same")) for e in listed], [("s:0", "Zeta marker XQ")])
        done = self.save(pid, again)
        self.assertEqual((done["state"], done["import_id"]), ("discarded", None), done)
        # one with a result still new: still asked about, saying a series of its name is there now
        left, _ = self.previewed(pid, {"labs.csv": CSV_HEAD + "03/14/2025,Zeta marker XR,4.2,U/L,1 - 9,,\n03/15/2025,Zeta marker XR,4.4,U/L,1 - 9,,\n"})
        self.save(pid, self.previewed(pid, {"labs.csv": CSV_HEAD + "03/14/2025,Zeta marker XR,4.2,U/L,1 - 9,,\n"})[0])
        again = self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()
        self.assertEqual([(e["name"], e.get("same")) for e in again["labs"]], [("Zeta marker XR", "Zeta marker XR")], again["labs"])
        self.assertTrue(again["lab_targets"])

    def test_a_reopened_review_asks_about_a_unit_as_a_fresh_one_does(self):
        head = "Date,Test,Result,Units,Reference Range\n"
        labs = lambda name, day, value, unit: {"labs.csv": f"{head}{day},{name},{value},{unit},1 - 99\n"}
        for name, later in (("Zeta marker", "Zeta marker"), ("zQx marker", "ZQX marker")):
            pid = self.profile(f"Units meanwhile {later}")
            left, _ = self.previewed(pid, labs(later, "03/15/2025", "47", "U/L"))
            self.save(pid, self.previewed(pid, labs(name, "03/14/2025", "92", "kat/L"))[0])
            fresh, _ = self.previewed(pid, labs(later, "03/15/2025", "47", "U/L"))
            again = self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()
            self.assertEqual([(q["kind"], q["name"], q["test"]) for q in fresh["units"]], [("chart", later, name)])
            self.assertEqual(again["units"], fresh["units"], again)
            # the names table keeps its row, so what's typed there isn't lost, and says the unit question is asked
            self.assertEqual([(e["name"], e.get("same"), e.get("asked")) for e in again["labs"]], [(later, name, True)])
            # a series picked there wins over the unit question
            r = self.robin.post(f"/api/profiles/{pid}/jobs/{left['id']}/confirm", headers=H,
                                json={"labs": {"s:0": "Ferritin"}, "units": {again["units"][0]["ref"]: {"choice": "apart"}}})
            self.assertEqual(r.status_code, 202, r.text)
            self.assertEqual(self.until(pid, left["id"], ("done", "failed"))["state"], "done")
            self.assertEqual(sorted(s["name"] for s in assembled(pid)["labs"]), sorted([name, "Ferritin"]))

    def test_a_reopened_review_says_what_was_kept_apart_before(self):
        pid = self.profile("Kept apart meanwhile")
        head = "Date,Test,Result,Units,Reference Range\n"
        labs = lambda day, unit: {"labs.csv": f"{head}{day},Zeta marker,47,{unit},1 - 99\n"}
        left, _ = self.previewed(pid, labs("03/16/2025", "U/L"))
        self.save(pid, self.previewed(pid, labs("03/14/2025", "kat/L"))[0])
        second, _ = self.previewed(pid, labs("03/15/2025", "U/L"))
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{second['id']}/confirm", headers=H,
                            json={"units": {second["units"][0]["ref"]: {"choice": "apart"}}})
        self.assertEqual(r.status_code, 202, r.text)
        self.until(pid, second["id"], ("done",))
        again = self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()
        self.assertEqual(again["units"], [], again)
        self.assertEqual([(e.get("kept_apart"), e.get("asked")) for e in again["labs"]], [(True, None)], again["labs"])

    def reopened(self, name, later, meanwhile):
        """A review of rows (name, unit, code) left open while meanwhile's were saved: (pid, the review read again)."""
        csv = lambda day, rows: {"labs.csv": "Date,Test,Result,Units,LOINC\n" + "".join(f"{day},{n},{4 + i},{u},{c}\n" for i, (n, u, c) in enumerate(rows))}
        pid = self.profile(name)
        left, _ = self.previewed(pid, csv("03/15/2025", later))
        self.save(pid, self.previewed(pid, csv("03/14/2025", meanwhile))[0])
        return pid, self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()

    def confirmed(self, pid, jid, **sent):
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/confirm", json=sent, headers=H)
        if r.status_code == 202:
            self.until(pid, jid, ("done", "failed"))
        return r.status_code

    def test_a_question_of_two_rows_goes_only_when_both_are_filed_elsewhere(self):
        pid, again = self.reopened("Two rows", [("ZQX marker", "g/L", ""), ("Zqx MARKER", "g/L", "")], [("zQx marker", "g/dL", "")])
        self.assertEqual([(q["of"], q["exact"], q["sure"]) for q in again["units"]], [([0, 1], True, False)], again["units"])
        ref = again["units"][0]["ref"]
        self.assertEqual(self.confirmed(pid, again["id"], labs={"s:0": "Ferritin"}), 400)   # the second row's still to answer
        self.assertEqual(self.confirmed(pid, again["id"], labs={"s:0": "Ferritin"}, units={ref: {"choice": "together"}}), 202)
        self.assertEqual(sorted({s["name"] for s in assembled(pid)["labs"]}), ["Ferritin", "zQx marker"])

    def test_the_series_picked_in_another_letter_case_is_the_one_saved_to(self):
        pid, again = self.reopened("Letter case", [("ZQX marker", "U/L", "")], [("zQx marker", "U/L", "")])
        self.assertEqual(self.confirmed(pid, again["id"], labs={"s:0": "zQx marker"}), 202)
        self.assertEqual({s["name"] for s in assembled(pid)["labs"]}, {"zQx marker"})

    def test_kept_apart_keeps_the_imports_name_whatever_the_box_says(self):
        pid, again = self.reopened("Apart, typed", [("ZQX marker", "g/L", "")], [("zQx marker", "g/dL", "")])
        ref = again["units"][0]["ref"]
        self.assertEqual(self.confirmed(pid, again["id"], labs={"s:0": "zQx marker"}, units={ref: {"choice": "apart"}}), 202)
        self.assertEqual(sorted((s["name"], s["unit"], s["n"]) for s in assembled(pid)["labs"]),
                         [("ZQX marker", "g/L", 1), ("zQx marker", "g/dL", 1)])

    def test_a_name_that_wont_join_its_namesake_is_marked(self):
        saved = [("Zeta marker", "kat/L", "11111-5")]
        for name, unit, code, own in (("Other code", "U/L", "22222-2", True), ("No code, other unit", "U/L", "", True),
                                      ("Same unit, other code", "kat/L", "22222-2", None)):
            with self.subTest(name):
                pid, again = self.reopened(name, [("Zeta marker", unit, code)], saved)
                self.assertEqual(again["units"], [])
                self.assertEqual([e.get("own_chart") for e in again["labs"]], [own], again["labs"])
                self.assertEqual(self.confirmed(pid, again["id"]), 202)
                self.assertEqual(len({(s["name"], s["unit"]) for s in assembled(pid)["labs"]}), 2 if own else 1)

    def test_dates_read_either_way_are_marked_to_be_shown(self):   # a spreadsheet's review shows this note open
        for name, files in (
                ("Labs either way", {"labs.csv": "Date,Test,Result,Units\n03/11/2026,Ferritin,85,ng/mL\nnot a day,Ferritin,86,ng/mL\n"}),
                ("Claims either way", {"claims.csv": "Date of service,Provider,Description,Billed,Plan paid,You owe\n"
                                                     "03/11/2026,Harbor Lab (fictional),Blood test,142.00,61.00,12.00\n"}),
                ("Payments either way", {"paid.csv": "Date,Paid to,Amount\n03/11/2026,Lakeside Clinic (fictional),40.00\n"})):
            with self.subTest(name):
                j, _ = self.previewed(self.profile(name), files)
                self.assertEqual(j["state"], "preview", j)
                self.assertEqual(len(j.get("check") or []), 1, j["warnings"])
                self.assertIn("could be read either way", j["check"][0])
                self.assertIn(j["check"][0], j["warnings"])
        j, _ = self.previewed(self.profile("No such dates"), {"labs.csv": "Date,Test,Result,Units\n2026-03-11,Ferritin,85,ng/mL\nnot a day,Ferritin,86,ng/mL\n"})
        self.assertTrue(j["warnings"])
        self.assertEqual(j["check"], [])

    # ---------------------------------------------------------------- (#2032) how a spreadsheet's dates read

    PAID = "Date,Paid to,Amount\n3/11/2026,Lakeside Clinic (fictional),-40.00\n3/11/2026,Harbor Lab (fictional),-12.00\n" \
           "2026-03-02,Corner Pharmacy (fictional),5.00\n"
    LABS = "Date,Test,Result,Units\n3/11/2026,Ferritin,85,ng/mL\n"

    def reread(self, pid, jid, body, ok=lambda j: True):
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{jid}/reread", json=body, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        j = self.until(pid, jid, ("preview", "failed"))
        self.assertTrue(j["state"] == "preview" and ok(j), j)
        return j

    def asked(self, j):
        """{file: (as, chosen)}, for files with one separator asked about."""
        out = {}
        for k, v in (j["dates"] or {}).items():
            (q,), = [list(v.values())]
            out[k] = (q["as"], q["chosen"])
        return out

    @staticmethod
    def pick(file, way="day first", sep="/"):
        return {"dates": {file: {sep: way}}}

    def days(self, j):
        return (j["range"]["from"], j["range"]["to"])

    def test_2032_dates_read_the_other_way_when_asked_and_saved_so(self):
        pid = self.profile("Dates asked")
        j, _ = self.previewed(pid, {"labs.csv": self.LABS})
        self.assertEqual((self.asked(j), self.days(j), len(j["check"])),
                         ({"labs.csv": ("month first", False)}, ("2026-03-11", "2026-03-11"), 1), j)
        self.assertEqual(j["dates"]["labs.csv"]["/"]["sample"], "3/11/2026")
        url = f"/api/profiles/{pid}/jobs/{j['id']}/reread"
        day = self.pick("labs.csv")
        for bad in (self.pick("other.csv"), self.pick("labs.csv", "Sideways!"), self.pick("labs.csv", sep="-"), {"dates": {"labs.csv": {}}},
                    {**day, "money_out": {"labs.csv": "positive"}}, {**day, "match_again": True}, {**day, "columns": {}},
                    {**day, "choose": {}}):
            r = self.robin.post(url, json=bad, headers=H)
            self.assertEqual(r.status_code, 400, bad)
            self.assertNotIn("Sideways", r.text, "never the text sent")
        self.assertEqual(self.robin.post(url, json=day, headers=H).status_code, 202, "owner")
        j = self.until(pid, j["id"], ("preview", "failed"))
        self.assertEqual((self.asked(j), self.days(j), j["check"]),
                         ({"labs.csv": ("day first", True)}, ("2026-11-03", "2026-11-03"), []), j)
        self.assertNotIn("either way", " ".join(j["warnings"]))
        j = self.reread(pid, j["id"], self.pick("labs.csv", "month first"))
        self.assertEqual((self.asked(j), self.days(j)[0], j["check"]), ({"labs.csv": ("month first", True)}, "2026-03-11", []))
        j = self.reread(pid, j["id"], day)
        done = self.save(pid, j)
        self.assertEqual(done["state"], "done", done)
        self.assertEqual([p[0][:10] for s in assembled(pid)["labs"] for p in s["pts"]], ["2026-11-03"])
        self.assertEqual(self.robin.post(url, json=day, headers=H).status_code, 409, "saved: not read again")
        # the same file read the same way again is all here already; read the other way, its rows are new ones
        again, _ = self.previewed(pid, {"labs.csv": self.LABS})
        again = self.reread(pid, again["id"], day)
        self.assertEqual(again["new"], False, again)
        other = self.reread(pid, again["id"], self.pick("labs.csv", "month first"))
        self.assertEqual(other["new"], True, other)

    def test_2032_a_viewer_is_refused_and_a_file_with_nothing_asked(self):
        j, _ = self.previewed(self.pid, {"labs.csv": self.LABS})
        url = f"/api/profiles/{self.pid}/jobs/{j['id']}/reread"
        self.assertEqual(self.kim.post(url, json=self.pick("labs.csv"), headers=H).status_code, 403)
        self.assertEqual(self.lee.post(url, json=self.pick("labs.csv"), headers=H).status_code, 404)
        j, _ = self.previewed(self.profile("Nothing asked"), {"labs.csv": "Date,Test,Result,Units\n3/14/2026,Ferritin,85,ng/mL\n"})
        self.assertIsNone(j["dates"])
        r = self.robin.post(f"/api/profiles/{j['profile_id']}/jobs/{j['id']}/reread", json=self.pick("labs.csv"), headers=H)
        self.assertEqual(r.status_code, 400, r.text)

    def test_2032_the_account_s_date_format_ticks_the_first_reading(self):
        url = "/api/settings/user/dates.format"
        self.addCleanup(lambda: self.robin.put(url, json={"value": ""}, headers=H))
        for fmt, sep, way in (("mdy", "-", "month first"), ("dmy", "/", "day first"), ("ymd", "/", "month first"),
                              ("ymd", "-", "day first"), ("", "/", "month first"), ("mdy", ".", "day first")):
            self.assertEqual(self.robin.put(url, json={"value": fmt}, headers=H).status_code, 200)
            j, _ = self.previewed(self.profile(f"Format {fmt} {sep}"), {"labs.csv": self.LABS.replace("/", sep)})
            self.assertEqual((self.asked(j), self.days(j)[0]),
                             ({"labs.csv": (way, False)}, "2026-03-11" if way == "month first" else "2026-11-03"), (fmt, sep))

    def test_2032_a_job_with_no_account_reads_as_before(self):   # the command line, a pull
        self.robin.put("/api/settings/user/dates.format", json={"value": "dmy"}, headers=H)
        self.addCleanup(lambda: self.robin.put("/api/settings/user/dates.format", json={"value": ""}, headers=H))
        pid = self.profile("No account")
        up = self.upload(pid, {"labs.csv": self.LABS})
        db = dbm.connect()
        try:
            jid = jobs.submit(db, pid, up, None)
        finally:
            db.close()
        j = self.until(pid, jid, ("preview", "failed"))
        self.assertEqual((self.asked(j), self.days(j)[0]), ({"labs.csv": ("month first", False)}, "2026-03-11"), j)

    def test_2032_dates_and_signs_each_survive_the_other(self):
        pid = self.profile("Dates and signs")
        j, _ = self.previewed(pid, {"paid.csv": self.PAID})
        self.assertEqual((j["signs"]["paid.csv"]["out"], j["signs"]["paid.csv"]["chosen"]), ("negative", False), j)
        jid, day = j["id"], self.pick("paid.csv")
        j = self.reread(pid, jid, day)   # signs nobody chose stay unchosen
        self.assertEqual((self.asked(j), j["signs"]["paid.csv"]["chosen"], self.days(j)[1]),
                         ({"paid.csv": ("day first", True)}, False, "2026-11-03"), j)
        j = self.reread(pid, jid, {"money_out": {"paid.csv": "positive"}})
        self.assertEqual((self.asked(j), j["signs"]["paid.csv"]["out"], self.days(j)[1]),
                         ({"paid.csv": ("day first", True)}, "positive", "2026-11-03"), j)
        j = self.reread(pid, jid, self.pick("paid.csv", "month first"))
        self.assertEqual((self.asked(j), j["signs"]["paid.csv"]["out"], j["signs"]["paid.csv"]["chosen"]),
                         ({"paid.csv": ("month first", True)}, "positive", True), j)
        # ...and a choice of which rows are care keeps both, and is kept by a dates reread
        j = self.reread(pid, jid, {"choose": {"all": False, "words": ["clinic", "lab"]}})
        self.assertEqual((self.asked(j), j["signs"]["paid.csv"]["out"], j["choice"]["kept"]),
                         ({"paid.csv": ("month first", True)}, "positive", 2), j)
        j = self.reread(pid, jid, day)
        self.assertEqual((self.asked(j), j["signs"]["paid.csv"]["out"], j["choice"]["kept"], j["choice"]["applied"]["words"]),
                         ({"paid.csv": ("day first", True)}, "positive", 2, ["clinic", "lab"]), j)

    def test_2032_two_files_keep_each_answer(self):
        pid = self.profile("Two files of dates")
        j, _ = self.previewed(pid, {"a.csv": self.LABS, "b.csv": "Date,Test,Result,Units\n5/6/2026,Ferritin,90,ng/mL\n"})
        j = self.reread(pid, j["id"], self.pick("a.csv"))
        self.assertEqual(self.asked(j), {"a.csv": ("day first", True), "b.csv": ("month first", False)})
        j = self.reread(pid, j["id"], self.pick("b.csv"))
        self.assertEqual((self.asked(j), self.days(j)), ({"a.csv": ("day first", True), "b.csv": ("day first", True)},
                                                        ("2026-06-05", "2026-11-03")))

    def test_2032_dates_are_kept_through_matching_columns(self):
        pid = self.profile("Dates and columns")
        files = {"drawn.csv": "Drawn on,What,Got,In\n3/11/2026,Ferritin,85,ng/mL\n"}
        j, _ = self.previewed(pid, files)
        cols = {"columns": {"drawn.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}}
        j = self.reread(pid, j["id"], cols)
        self.assertEqual(self.asked(j), {"drawn.csv": ("month first", False)}, j)
        jid = j["id"]
        j = self.reread(pid, jid, self.pick("drawn.csv"))   # keeps the columns...
        self.assertEqual((self.asked(j), self.days(j)[0], bool(j["csv_columns"])),
                         ({"drawn.csv": ("day first", True)}, "2026-11-03", True), j)
        j = self.reread(pid, jid, {"match_again": True}, lambda j: j["columns"])   # ...and they keep the dates
        j = self.reread(pid, jid, cols)
        self.assertEqual((self.asked(j), self.days(j)[0]), ({"drawn.csv": ("day first", True)}, "2026-11-03"), j)
        done = self.save(pid, j)
        self.assertEqual(done["state"], "done", done)
        # the columns remembered: the next file of them is asked too
        j, _ = self.previewed(pid, {"next.csv": "Drawn on,What,Got,In\n4/5/2026,Ferritin,86,ng/mL\n"})
        self.assertEqual((self.asked(j), bool(j["csv_map_used"])), ({"next.csv": ("month first", False)}, True), j)
        j = self.reread(pid, j["id"], self.pick("next.csv"))
        self.assertEqual((self.days(j)[0], bool(j["csv_map_used"])), ("2026-05-04", True), j)

    def test_2032_each_separator_of_a_file_is_asked_on_its_own(self):
        pid = self.profile("Mixed separators")
        j, _ = self.previewed(pid, {"labs.csv": "Date,Test,Result,Units\n3/11/2026,Ferritin,85,ng/mL\n"
                                                "04-05-2026,Ferritin,86,ng/mL\n06.07.2026,Ferritin,87,ng/mL\n"})
        said = lambda j: {s: (q["as"], q["chosen"], q["n"]) for s, q in j["dates"]["labs.csv"].items()}
        self.assertEqual(said(j), {"/": ("month first", False, 1), "-": ("day first", False, 1), ".": ("day first", False, 1)}, j)
        j = self.reread(pid, j["id"], self.pick("labs.csv", "month first", "-"))
        self.assertEqual((said(j), self.days(j), len(j["check"])),
                         ({"/": ("month first", False, 1), "-": ("month first", True, 1), ".": ("day first", False, 1)},
                          ("2026-03-11", "2026-07-06"), 2), j)
        j = self.reread(pid, j["id"], self.pick("labs.csv"))   # the dashes' answer stays
        self.assertEqual({s: x[:2] for s, x in said(j).items()},
                         {"/": ("day first", True), "-": ("month first", True), ".": ("day first", False)}, j)

    TWO_DATES = "Drawn on,Reported on,What,Got\n3/11/2026,4/12/2026,Ferritin,85\n"

    @staticmethod
    def columns(file, date=0):
        return {"columns": {file: {str(date): "date", "2": "test", "3": "value"}}}

    def test_2032_an_answer_is_dropped_with_another_date_column(self):
        pid = self.profile("Another date column")
        j, _ = self.previewed(pid, {"drawn.csv": self.TWO_DATES})
        jid = self.reread(pid, j["id"], self.columns("drawn.csv"))["id"]
        self.reread(pid, jid, self.pick("drawn.csv"))
        self.reread(pid, jid, {"match_again": True}, lambda j: j["columns"])
        j = self.reread(pid, jid, self.columns("drawn.csv", date=1))
        self.assertEqual((self.asked(j), self.days(j)[0]), ({"drawn.csv": ("month first", False)}, "2026-04-12"), j)
        self.reread(pid, jid, {"match_again": True}, lambda j: j["columns"])   # ...and it doesn't come back
        j = self.reread(pid, jid, self.columns("drawn.csv"))
        self.assertEqual(self.asked(j), {"drawn.csv": ("month first", False)}, j)

    def test_2032_remembered_columns_changed_since_the_review(self):
        for date, answer in ((0, ("day first", True)), (1, ("month first", False))):
            with self.subTest(date=date):
                pid = self.profile(f"Changed map {date}")
                j, _ = self.previewed(pid, {"first.csv": self.TWO_DATES})
                self.save(pid, self.reread(pid, j["id"], self.columns("first.csv")))
                j, _ = self.previewed(pid, {"drawn.csv": self.TWO_DATES.replace(",85", ",86")})
                self.assertTrue(j["csv_map_used"], j)
                # the remembered columns changed since: another date column, or (date 0) Got left for another column
                db = dbm.connect()
                try:
                    with dbm.transaction(db):
                        csvmap.remember(db, pid, None, ["Drawn on", "Reported on", "What", "Got"],
                                        {date: "date", 2: "test", 3: "value", **({1: "panel"} if date == 0 else {})}, None)
                finally:
                    db.close()
                jid = j["id"]
                j = self.reread(pid, jid, self.pick("drawn.csv"), lambda j: j["columns"])   # not read with them unseen
                j = self.reread(pid, jid, self.columns("drawn.csv", date=date))
                self.assertEqual(self.asked(j), {"drawn.csv": answer}, j)

    def test_2032_a_second_file_of_one_header_row_keeps_its_answer_only_with_its_date_column(self):
        head = "Drawn on,Sent on,What,Got,In\n"
        cols = lambda file, date: {"columns": {file: {str(date): "date", "2": "test", "3": "value", "4": "unit"}}}
        files = {"a.csv": head + "4/12/2026,5/6/2026,Ferritin,85,ng/mL\n", "b.csv": head + "7/8/2026,9/10/2026,Ferritin,90,ng/mL\n"}
        for date, answered, notes, day in ((1, False, 2, "2026-09-10"), (0, True, 1, "2026-08-07")):
            with self.subTest(date=date):
                pid = self.profile(f"Two of one header {date}")
                j, _ = self.previewed(pid, {"first.csv": head + "1/2/2026,3/4/2026,Ferritin,80,ng/mL\n"})
                self.save(pid, self.reread(pid, j["id"], cols("first.csv", 0)))
                j, _ = self.previewed(pid, files)
                self.assertEqual(list(j["csv_map_used"]), ["a.csv"], j)   # named by its header row's first file alone
                jid = j["id"]
                self.reread(pid, jid, self.pick("b.csv"))
                self.reread(pid, jid, {"match_again": True}, lambda j: j["columns"])
                j = self.reread(pid, jid, cols("a.csv", date))
                self.assertEqual((self.asked(j)["b.csv"], len(j["check"]), self.days(j)[1]),
                                 (("day first" if answered else "month first", answered), notes, day), j)

    def test_2032_date_columns_of_a_summary_missing_parts(self):
        self.assertEqual(jobs._date_columns({"csv_map_used": {"a.csv": {}}, "csv_columns": {
            "b.csv": {"columns": {"0": "date"}}, "c.csv": {"files": {"c.csv": 1}},
            "d.csv": {"files": {"d.csv": 1}, "columns": {"2": "date"}}}}), {"d.csv": "2"})

    def test_2032_the_child_s_questions_are_checked(self):
        q = {"sample": "3/11/2026", "items": ["a", "b"], "n": 1, "as": "day first", "chosen": False}
        self.assertEqual(jobs._check_dates({"a.csv": {"/": q}}, {"a.csv": "x"}), {"a.csv": {"/": q}})
        for bad in (None, [], {}, {"b.csv": {"/": q}}, {"a.csv": []}, {"a.csv": {}}, {"a.csv": q}, {"a.csv": {":": q}},
                    *({"a.csv": {"/": {**q, **x}}} for x in ({"more": 1}, {"sample": "x" * 11}, {"items": ["a"]},
                                                           {"items": ["a", "x" * 61]}, {"n": 0}, {"n": True}, {"as": "x"},
                                                           {"chosen": 1}))):
            self.assertIsNone(jobs._check_dates(bad, {"a.csv": "x"}), bad)

    def test_two_refreshes_of_one_preview_together(self):   # #521: neither fails on the file, both see the new summary
        pid = self.profile("Refreshed together")
        files = {"labs.csv": CSV_HEAD + "03/14/2025,Zeta marker XS,4.2,U/L,1 - 9,,\n"}
        left = [self.previewed(pid, files)[0] for _ in range(5)]
        self.save(pid, self.previewed(pid, files)[0])   # each left open now has its lab names to plan again: a file to write

        def fresh(jid, ready):
            db = dbm.connect()
            try:
                ready.wait()
                jobs.freshen(db, pid, jid)
            finally:
                db.close()
        with self.assertNoLogs("sanguity.jobs", logging.WARNING):   # freshen logs what it can't read again, and returns
            for j in left:
                ready = threading.Barrier(2)
                ts = [threading.Thread(target=fresh, args=(j["id"], ready)) for _ in range(2)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join()
        for j in left:
            again = self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()
            self.assertEqual((again["new"], again["labs"]), (False, []), again)
            listed = json.loads(crypto.read_file(jobs.preview_path(pid, j["id"])))["labs"]["listed"]
            self.assertEqual([e.get("same") for e in listed], ["Zeta marker XS"])
        folder = os.path.dirname(jobs.preview_path(pid, left[0]["id"]))
        self.assertEqual([n for n in os.listdir(folder) if n.endswith(".tmp")], [])   # nothing left half-written

        # cancelled while it's read again: its file doesn't come back
        files = {"labs.csv": CSV_HEAD + "03/14/2025,Zeta marker XT,4.2,U/L,1 - 9,,\n"}
        left, _ = self.previewed(pid, files)
        self.save(pid, self.previewed(pid, files)[0])
        write = crypto.write_file

        def cancelled_first(path, data):
            other = dbm.connect()
            try:
                jobs.discard(other, pid, left["id"], {"id": self.uids["robin"], "username": "robin"})
            finally:
                other.close()
            write(path, data)
        db = dbm.connect()
        try:
            with mock.patch.object(jobs.crypto, "write_file", cancelled_first):
                jobs.freshen(db, pid, left["id"])
        finally:
            db.close()
        self.assertFalse(os.path.exists(jobs.preview_path(pid, left["id"])))
        self.assertEqual(self.robin.get(f"/api/profiles/{pid}/jobs/{left['id']}").json()["state"], "discarded")

    def test_apple_health_again_is_all_duplicates(self):   # #497: its activity and workouts, and its lists' entries, too
        pid = self.profile("Apple Health again")
        files = {"apple_health_export/" + k: v for k, v in
                 folder_files(os.path.join(FIX, "apple-health", "health-records", "apple_health_export")).items()}
        first, _ = self.previewed(pid, files)
        self.assertTrue(first["new"])
        self.assertGreater(first["counts"]["watch_days"], 0)
        self.assertGreater(first["counts"]["workouts"], 0)
        self.assertNotIn("watch", first["duplicates"])
        self.assertEqual(self.save(pid, first)["state"], "done")
        again, _ = self.previewed(pid, files)
        self.assertFalse(again["new"], again)
        self.assertEqual((again["counts"]["watch_days"], again["counts"]["workouts"]), (0, 0), again["counts"])
        self.assertEqual(again["duplicates"]["watch"], {"watch_days": first["counts"]["watch_days"], "workouts": first["counts"]["workouts"]})
        # every duplicate counted is listed: the lists' entries (an allergy, a problem) with no box to keep them
        d = again["duplicates"]
        listed = {(i["kind"], i["ref"] is None) for i in d["items"]}
        self.assertTrue({("allergy", True), ("problem", True)} <= listed, d["items"])
        self.assertEqual(sum(1 for i in d["items"] if i["ref"] is None), d["other"])
        done = self.save(pid, again)
        # nothing new, its wearable's days and workouts too: no import at all, cancelled with its upload (#547)
        self.assertEqual((done["state"], done["import_id"], done["message"]), ("discarded", None, jobs.NOTHING_NEW), done)
        # a watch summary against the one the profile has: only what it lacks, or has with another value
        have = {"metrics": [{"key": "steps", "pts": [["2025-05-30", 3200], ["2025-05-31", 10]]}],
                "exercise": [{"start": "2025-05-30T07:00:00Z", "key": "w1"}], "bp_readings": [["2025-05-30T08:00:00Z", 120, 80, "Phone", "App"]]}
        new = {"metrics": [{"key": "steps", "pts": [["2025-05-30", 3200], ["2025-05-31", 11], ["2025-06-01", 5]]},
                           {"key": "sleep", "pts": [["2025-05-30", 7]]}],
               "exercise": [{"start": "2025-05-30T07:00:00+00:00"}, {"start": "2025-05-31T07:00:00Z", "key": "w1"},
                            {"start": "2025-06-01T07:00:00Z", "key": "w2"}],
               "bp_readings": [["2025-05-30T08:00:30Z", 120, 80, "Watch", "Health"], ["2025-05-30T09:00:00Z", 121, 80, "Watch", "Health"]]}
        from server import watch_store
        left = watch_store.unseen(have, new)
        self.assertEqual([(m["key"], m["pts"]) for m in left["metrics"]], [("steps", [["2025-05-31", 11], ["2025-06-01", 5]]), ("sleep", [["2025-05-30", 7]])])
        self.assertEqual([x.get("key") for x in left["exercise"]], ["w2"])   # the same start, or the same key: there
        self.assertEqual([r[0] for r in left["bp_readings"]], ["2025-05-30T09:00:00Z"])   # the same minute and values: there
        self.assertIs(watch_store.unseen(None, new), new)

    def test_review_samples_what_is_new(self):   # #282: a few of each kind, latest first, the duplicates left out
        pid = self.profile("Samples")
        j, _ = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH})
        self.save(pid, j)
        j, _ = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH + APRIL})
        self.assertEqual(j["profile_id"], pid)
        s = j["samples"]
        self.assertEqual(sorted((r["t"][:10], r["name"], r["value"], r["unit"]) for r in s["results"]),
                         [("2025-04-02", "Ferritin", "85", "ng/mL"), ("2025-04-02", "Hemoglobin", "13.8", "g/dL")])   # not March's
        self.assertEqual([r["t"][:10] for r in s["events"]["lab"]], ["2025-04-02"])
        self.assertEqual((s["allergies"], s["problems"], s["upcoming"]), ([], [], []))
        # #1102: each time as the records give it, its offset kept, for the page to say its day in the person's zone as
        # the Timeline does: a stay from 21:40 in Chicago is the next day in London (it was cut to its source's date)
        pid = self.profile("Samples FHIR")
        j, _ = self.previewed(pid, folder_files(os.path.join(FIX, CASES["fhir"])))
        self.assertEqual(j["samples"]["events"]["stay"], [{"t": "2025-06-10T21:40:00-05:00", "title": "Hospital stay · Riverside General Hospital"}])
        self.assertEqual(sorted(p["t"] for p in j["samples"]["problems"]), ["2024-11-20", "2025-06-10"], "a problem's a date, as the Overview's")
        # a C-CDA: its kinds, each at most SAMPLES, latest first; a value as reported with its unit in it shown as the number
        pid = self.profile("Samples C-CDA")
        j, _ = self.previewed(pid, folder_files(os.path.join(FIX, CASES["ccda"])))
        s = j["samples"]
        for k, n in j["counts"]["kinds"].items():
            rows = s["events"].get(k, [])
            self.assertEqual(len(rows), min(n, preview.SAMPLES), k)
            self.assertEqual([r["t"] for r in rows], sorted((r["t"] for r in rows), reverse=True), k)
            self.assertTrue(all(r["title"] for r in rows), rows)
        self.assertEqual(len(s["results"]), preview.SAMPLES)
        self.assertTrue(all(not re.search(r"[A-Za-z\[]", r["value"]) for r in s["results"]), s["results"])
        # a value as reported that's only its number, as the one reader of a number reads it (#874: a reader of its
        # own, PLAIN, read "1.2E-3" as more than one), else its number
        self.assertEqual([preview.samples({"labs": [{"name": "K", "unit": "mmol/L", "pts": [["2025-01-0%d" % (n + 1), x, None, None, "", v]]}]})["results"][0]["value"]
                          for n, (x, v) in enumerate([(4.5, "4,5"), (5, "=<5"), (1250, "1,250"), (0.0012, "1.2E-3"), (82, "82 mm[Hg]"), (4.5, "")])],
                         ["4,5", "=<5", "1,250", "1.2E-3", "82", "4.5"])
        self.assertEqual(len(s["allergies"]), j["counts"]["allergies"])
        self.assertTrue(s["allergies"][0]["title"].startswith("Allergy: "), s["allergies"])
        self.assertEqual(len(s["problems"]), j["counts"]["problems"])

    def test_keep_a_duplicate_anyway(self):
        pid = self.profile("Keep")
        files = folder_files(os.path.join(FIX, CASES["fhir"]))
        self.save(pid, self.previewed(pid, files)[0])
        before = count(pid)
        j, _ = self.previewed(pid, files)
        visit = next(i for i in j["duplicates"]["items"] if i["kind"] == "visit")
        done = self.save(pid, j, keep=[visit["ref"]])
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(count(pid)["events"], before["events"] + 1)
        db = dbm.connect()
        try:
            a = [x for x in activity.for_profile(db, pid, action="import") if x["detail"].get("job") == j["id"]]
            self.assertEqual(a[0]["detail"]["kept"], 1)
        finally:
            db.close()

    def test_one_ticked_adds_only_it(self):   # #887
        """Ticking one duplicate to add anyway adds only that result (preview.keep), with its own row, in a lab day
        holding only it. A C-CDA document of four results at one time uploaded again, ALT ticked: _settle kept its
        report's labitem for ALT's row, every row of it, and _with_rows took each other row's result for a copy kept for
        its row, so the review's button said "Add 1 lab result" and the save added 4, a second "4 lab results" for the
        same draw. Ticking the lab day adds each of its results, as before."""
        t = "2025-10-07T07:45:00"
        rows = [("ALT", "U/L", t, "45", "10-40"), ("C-Reactive Protein", "mg/L", t, "5", "<=5"), ("Potassium", "mmol/L", t, "5.1", "3.5-5.0"),
                ("Sodium", "mmol/L", t, "140", "135-145")]
        doc, pid = {"portal.xml": M.ccda(rows)}, self.profile("One ticked")
        self.assertEqual(self.save(pid, self.previewed(pid, doc)[0])["state"], "done")
        n = count(pid)

        def days():   # the lab days at that time: (title, each of its rows' test and value), as saved
            got = assembled(pid)
            self.assertEqual(rowless(got), [], "every result with its row in its own import's lab day")
            return sorted((e["title"], [r[:2] for i in got["details"][str(e["id"])]["ids"] for r in got["details"][str(i)]["rows"]])
                          for e in got["events"] if e["k"] == "lab" and e["t"][:16] == t[:16])
        every = ("4 lab results", [[x[0], x[3]] for x in rows])
        j, _ = self.previewed(pid, doc)
        refs = {i["title"]: i["ref"] for i in j["duplicates"]["items"]}
        self.assertEqual((j["new"], j["duplicates"]["results"]), (False, len(rows)), j["duplicates"])
        done = self.save(pid, j, keep=[refs["ALT"]])
        self.assertEqual((done["state"], done["counts"]["results"], done["counts"]["kinds"]), ("done", 1, {"lab": 1}), done)
        self.assertEqual(count(pid)["results"], n["results"] + 1, "ALT alone added")
        self.assertEqual(days(), [("1 lab result", [["ALT", "45"]]), every], "its own row, in a lab day holding only it")
        j, _ = self.previewed(pid, doc)   # the lab day ticked: each of its results
        refs = {i["kind"]: i["ref"] for i in j["duplicates"]["items"]}
        done = self.save(pid, j, keep=[refs["lab"]])
        self.assertEqual((done["state"], done["counts"]["results"]), ("done", len(rows)), done)
        self.assertEqual(days(), [("1 lab result", [["ALT", "45"]]), every, every])

    def test_a_text_result_ticked_adds_it_with_its_row(self):   # #901
        """A text result ticked to add anyway is kept with its row, in a lab day holding only it, as a number is
        (#887): a C-CDA document of a urine colour and two numbers uploaded again, the urine colour ticked under
        "Already here". keep() made its text results new but kept only its points' rows, so it was saved with no row and
        no lab day, counted in every lab day of its date."""
        t = "2025-10-08T07:45:00"
        rows = [("Color of Urine", "", t, "Yellow", ""), ("Potassium", "mmol/L", t, "5.1", "3.5-5.0"), ("Sodium", "mmol/L", t, "140", "135-145")]
        doc, pid = {"portal.xml": M.ccda(rows)}, self.profile("A text result ticked")
        self.assertEqual(self.save(pid, self.previewed(pid, doc)[0])["state"], "done")
        n = count(pid)
        j, _ = self.previewed(pid, doc)
        refs = {i["title"]: i["ref"] for i in j["duplicates"]["items"]}
        self.assertFalse(j["new"], j["duplicates"])
        done = self.save(pid, j, keep=[refs["Color of Urine"]])
        self.assertEqual((done["state"], done["counts"]["kinds"]), ("done", {"lab": 1}), done)
        got = assembled(pid)
        self.assertEqual(rowless(got), [], "kept with its row")
        self.assertEqual(count(pid)["results"], n["results"], "no number added")
        self.assertEqual(sorted((e["title"], [r[:2] for i in got["details"][str(e["id"])]["ids"] for r in got["details"][str(i)]["rows"]])
                                for e in got["events"] if e["k"] == "lab"),
                         [("1 lab result", [["Color of Urine", "Yellow"]]), ("3 lab results", [[x[0], x[3]] for x in rows])], "in a lab day holding only it")
        self.assertEqual([x[1] for s in got["labs"] if s["name"] == "Color of Urine" for x in s.get("txt") or []], ["Yellow", "Yellow"])

    def test_a_lab_draw_kept_anyway_keeps_its_text_results(self):   # #1534
        """A lab draw already here ticked to add anyway is saved with each of its results, a text result too, each with
        its row: a C-CDA document of a urine colour and a potassium uploaded again, its lab day ticked under "Already
        here". keep() kept the draw's labitems with every row but left the text result a duplicate (dups["txt"]), so the
        second lab day said "2 lab results" and only the potassium was added, the urine colour's row with no result of
        its own (crossmatch.lab_faults)."""
        t = "2025-10-09T07:45:00"
        rows = [("Color of Urine", "", t, "Yellow", ""), ("Potassium", "mmol/L", t, "5.1", "3.5-5.0")]
        doc, pid = {"portal.xml": M.ccda(rows)}, self.profile("A lab draw kept anyway")
        self.assertEqual(self.save(pid, self.previewed(pid, doc)[0])["state"], "done")
        j, _ = self.previewed(pid, doc)
        self.assertFalse(j["new"], j["duplicates"])
        lab = next(i["ref"] for i in j["duplicates"]["items"] if i["kind"] == "lab")
        done = self.save(pid, j, keep=[lab])
        self.assertEqual((done["state"], done["counts"]["results"]), ("done", 2), done)
        got = assembled(pid)
        self.assertEqual(rowless(got), [], "each result with its row")
        said = lambda name, f: [x[1] for s in got["labs"] if s["name"].startswith(name) for x in s.get(f) or []]   # noqa: E731
        self.assertEqual((said("Color of Urine", "txt"), len(said("Potassium", "pts"))), (["Yellow", "Yellow"], 2), "both saved again")
        # a report sent again with its Hemoglobin's range corrected (an update in place, #869), its lab day ticked: the
        # corrected result is added with its row too, the one here left as it was (it was updated, its row saved empty)
        def report(lo, hi):
            hgb = {"resourceType": "Observation", "id": "hgb-1534", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                   "code": {"coding": [{"system": "http://loinc.org", "code": "718-7"}], "text": "Hemoglobin"}, "effectiveDateTime": t,
                   "valueQuantity": {"value": 13.0, "unit": "g/dL"}, "referenceRange": [{"low": {"value": lo}, "high": {"value": hi}}]}
            colour = {"resourceType": "Observation", "id": "col-1534", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                      "code": {"coding": [{"system": "http://loinc.org", "code": "5778-6"}], "text": "Color of Urine"}, "effectiveDateTime": t,
                      "valueString": "Yellow"}
            rep = {"resourceType": "DiagnosticReport", "id": "rep-1534", "status": "final", "code": {"text": "Panel"}, "effectiveDateTime": t,
                   "result": [{"reference": "Observation/hgb-1534"}, {"reference": "Observation/col-1534"}]}
            return {"labs.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in (hgb, colour, rep)]})}
        pid = self.profile("A lab draw sent again kept anyway")
        self.assertEqual(self.save(pid, self.previewed(pid, report(13.5, 17.5))[0])["state"], "done")
        j, _ = self.previewed(pid, report(12.0, 15.5))
        self.assertEqual(j["duplicates"]["updates"], 1, j["duplicates"])
        done = self.save(pid, j, keep=[next(i["ref"] for i in j["duplicates"]["items"] if i["kind"] == "lab")])
        self.assertEqual((done["state"], done["counts"]["results"]), ("done", 2), done)
        got = assembled(pid)
        self.assertEqual(rowless(got), [], "each result with its row")
        self.assertEqual(sorted(tuple(p[2:4]) for s in got["labs"] if s["name"] == "Hemoglobin" for p in s["pts"]), [(12.0, 15.5), (13.5, 17.5)])
        self.assertEqual(said("Color of Urine", "txt"), ["Yellow", "Yellow"])

    def test_a_lab_day_says_what_it_holds_wherever_its_list_changes(self):   # #889
        """A lab day kept with less than it had, or more, is titled for what it holds and lists only its tests, by one
        function (common.lab_day_counted) wherever its list changes: an import's duplicates left out (preview.trim), a
        sync's lab day joined or undone (sync._labday_body), an event hidden (edits.apply), a result said to be the same
        as another (crossmatch._tidy). preview.trim counted its title (#887) but kept the importer's list of tests:
        Potassium typed in, then again with Glucose and Sodium, said "2 lab results · Glucose, Potassium, Sodium"; sync's
        "1 lab result" sat under "CBC with differential, Lab results" for the ALT alone. A title of another form (a
        build's "Lab draw") is kept, its list with it."""
        pid, c = self.profile("Typed, one here already"), self.robin
        row = lambda test, v, u, r: {"date": "2025-11-13", "time": "07:45", "test": test, "value": v, "unit": u, "range": r}   # noqa: E731
        k = row("Potassium", "5.1", "mmol/L", "3.5-5.1")
        typed = lambda rows: c.post(f"/api/profiles/{pid}/manual", json={"rows": rows, "save": True}, headers=H)   # noqa: E731
        self.assertEqual(typed([k]).status_code, 200)
        r = typed([k, row("Glucose", "99", "mg/dL", "70-99"), row("Sodium", "140", "mmol/L", "135-145")])
        self.assertEqual((r.status_code, r.json().get("skipped")), (200, 1), r.text)
        days = lambda pid: sorted((e["title"], e.get("sub"), e.get("abn")) for e in assembled(pid)["events"] if e["k"] == "lab")   # noqa: E731
        self.assertEqual(days(pid), [("1 lab result", "Potassium", None), ("2 lab results", "Glucose, Sodium", None)], "typed in")
        sodium = next(e["id"] for e in assembled(pid)["events"] if e["k"] == "labitem" and e["title"] == "Sodium")
        r = c.post(f"/api/profiles/{pid}/edits", json={"event": sodium, "action": "hide"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(days(pid), [("1 lab result", "Glucose", None), ("1 lab result", "Potassium", None)], "an event hidden")
        up = self.profile("Uploaded, one here already")
        sheet = "Date,Time,Test,Value,Unit,Reference range,Panel\n2025-11-13,07:45,Potassium,5.1,mmol/L,3.5-5.1,BMP\n"
        self.save(up, self.previewed(up, {"a.csv": sheet})[0])
        self.save(up, self.previewed(up, {"b.csv": sheet + "2025-11-13,07:45,Glucose,120,mg/dL,70-99,Glucose\n"})[0])
        self.assertEqual(days(up), [("1 lab result", "BMP", None), ("1 lab result", "Glucose", 1)], "an upload")
        # a sync's lab day (sync._labday_body: joined by a pull, handed over or put back on Undo) said for the labitems
        # it lists, and a lab day whose row is folded into another source's (crossmatch._tidy)
        from server import sync
        t = "2025-11-13T07:45:00"
        cbc = [["Hemoglobin", "12.1", "g/dL", "13.5-17.5", "L"], ["Platelet Count", "455", "10*3/uL", "150-400", "H"]]
        data = {"events": [{"id": 1, "t": t, "k": "lab", "title": "3 lab results", "sub": "CBC with differential, Lab results", "abn": 3, "key": "x:labday:1"},
                           {"id": 2, "t": t, "k": "labitem", "title": "CBC with differential", "hidden": 1, "abn": 2, "key": "x:r1"},
                           {"id": 3, "t": t, "k": "labitem", "title": "Lab results", "hidden": 1, "abn": 1, "key": "x:r2"}],
                "details": {"1": {"type": "labday", "ids": [2, 3]},
                            "2": {"type": "result", "order": "CBC with differential", "rows": cbc},
                            "3": {"type": "result", "order": "Lab results", "rows": [["ALT", "60", "U/L", "7-56", "H"]]}},
                "labs": [], "costs": []}
        sp, db = self.profile("A sync's lab day"), dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, sp, data, "sync", fmt="fhir")
            ev = {(b := json.loads(crypto.dec(r["body"])))["title"]: (r["id"], b) for r in db.execute("SELECT id, body FROM events WHERE profile_id=?", (sp,))}
            said = sync._labday_body(db, ev["3 lab results"][1], [ev["Lab results"][0]])
        finally:
            db.close()
        self.assertEqual((said["title"], said["sub"], said["abn"]), ("1 lab result", "Lab results", 1), "a sync's")
        folded = json.loads(json.dumps(data))
        folded["details"]["2"]["rows"][1] = None   # (crossmatch._fold_row: the Platelets' row folded into another's)
        crossmatch._tidy(folded, {2})
        self.assertEqual([(e["title"], e["sub"], e.get("abn")) for e in folded["events"] if e["k"] == "lab"],
                         [("2 lab results", "CBC with differential, Lab results", 2)], "a row folded into another source's")
        built = {**data, "events": [{**data["events"][0], "title": "Lab draw", "sub": "3 results"}] + data["events"][1:]}
        self.assertEqual({k: v for k, v in common.lab_day_counted(built["events"][0], [(data["events"][2], data["details"]["3"])]).items() if k != "abn"},
                         {k: v for k, v in built["events"][0].items() if k != "abn"}, "a title of another form kept, its list with it")

    def test_a_trimmed_lab_day_still_holds_together(self):
        data = {"events": [{"id": 1, "t": "2025-05-01", "k": "lab", "title": "2 results", "key": "x:labday:2025-05-01"},
                           {"id": 2, "t": "2025-05-01", "k": "labitem", "title": "CBC", "hidden": True, "key": "x:r1"},
                           {"id": 3, "t": "2025-05-01", "k": "labitem", "title": "Iron", "hidden": True, "key": "x:r2"}],
                "details": {"1": {"type": "labday", "ids": [2, 3]}, "2": {"type": "result"}, "3": {"type": "result"}},
                "labs": [], "costs": []}
        dups = {"events": {"1", "2"}, "points": {}, "txt": {}, "series": set(), "meta": {}}
        preview._settle_labdays(data, dups, set())
        self.assertEqual(dups["events"], {"2"})   # the day stays: one of its results is new
        new = preview.trim(data, dups)
        self.assertEqual([e["id"] for e in new["events"]], [1, 3])
        self.assertEqual(new["details"]["1"]["ids"], [3])
        self.assertEqual(reg.check({"data": new, "warnings": []}), [])
        dups = {"events": {"2", "3"}, "points": {}, "txt": {}, "series": set(), "meta": {}}
        preview._settle_labdays(data, dups, set())
        self.assertEqual(dups["events"], {"1", "2", "3"})   # every result there already: the day goes too
        self.assertEqual(preview.keep(data, dups, ["e:3"])["events"], {"2"})   # keeping a result keeps its day

    def test_a_result_here_keeps_what_its_upload_says(self):   # #846, #868
        """A lab result already here (its test, time and value) is a duplicate only where its copy in the upload says
        nothing of its range and flag that a copy here doesn't, and its row in the upload's lab day goes too: the same
        file again is all duplicates; the same FHIR observation sent again with its reference range is that result,
        updated in place with it (#869: it added a copy, #868 its row too); a spreadsheet of it, its own lab day, adds its
        copy for that day's row; a copy with another range than the one here is another result's, kept with its row,
        and left out where the upload gives it none (#868). The review counts each ("copies") by what it brings, and the
        records read the copies as one result, High (crossmatch.copies: the copy with none given the other's range)."""
        pid = self.profile("Copies with their own report")
        obs = lambda rng, value=5.2: {"resourceType": "Bundle", "type": "collection", "entry": [{"resource": {
            "resourceType": "Observation", "id": "k1", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": "2823-3"}], "text": "Potassium"}, "effectiveDateTime": "2025-06-02T08:30:00",
            "valueQuantity": {"value": value, "unit": "mmol/L"}, **({"referenceRange": [rng]} if rng else {})}}]}
        bare = {"potassium.json": json.dumps(obs(None))}
        self.assertEqual(self.save(pid, self.previewed(pid, bare)[0])["state"], "done")
        j, _ = self.previewed(pid, bare)   # the same file again
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("copies", 0)), (False, 1, 0), j["duplicates"])
        self.save(pid, j)
        ranged = {"potassium.json": json.dumps(obs({"low": {"value": 3.5}, "high": {"value": 5.1}, "text": "3.5-5.1"}))}
        j, _ = self.previewed(pid, ranged)   # sent again with its range: the same result, updated in place with it (#869)
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("copies", 0), j["duplicates"]["updates"], j["counts"]["results"]),
                         (True, 0, 0, 1, 0), j["duplicates"])
        self.assertEqual(j["possible"], [], "said as updated, not as possibly the same")
        self.assertEqual(self.save(pid, j)["state"], "done")
        j, _ = self.previewed(pid, ranged)   # and again: nothing it says isn't here now
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("copies", 0)), (False, 1, 0), j["duplicates"])
        self.save(pid, j)
        sheet = {"labs.csv": "Date,Time,Test,Value,Unit\n2025-06-02,08:30,Potassium,5.2,mmol/L\n"}
        j, _ = self.previewed(pid, sheet)   # a spreadsheet of it, no range: kept with its own lab day's row
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("copies", 0), j["duplicates"]["brings"]),
                         (True, 0, 1, {"row": 1}), j["duplicates"])
        self.assertEqual(self.save(pid, j)["state"], "done")
        other = {"labs.csv": "Date,Time,Test,Value,Unit,Reference range\n2025-06-02,08:30,Potassium,5.2,mmol/L,3.5-5.3\n"}
        db = dbm.connect()
        try:
            data = reg.get("csv").parse({"labs.csv": self.write_tmp(other["labs.csv"])})["data"]
            dups = preview.find(db, pid, "csv", data)
            self.assertEqual((dups["points"], dups["copies"], dups["brings"]), ({0: set()}, {0: {0}}, {0: {0: "range"}}),
                             "another range: another result's copy, kept with its row")
            data["events"], data["details"] = [], {}   # (#868: no lab day of its own, its range alone telling it apart)
            dups = preview.find(db, pid, "csv", data)
            self.assertEqual((dups["points"], dups["copies"]), ({0: {0}}, {0: set()}), "left out: never a result without its row")
            got = records.assemble(db, pid)
        finally:
            db.close()
        pts = [p for s in got["labs"] if s["name"] == "Potassium, Blood" for p in s["pts"]]
        self.assertEqual([(p[2], p[3], p[4]) for p in pts], [(3.5, 5.1, "H")] * 2, "each copy the one result's range, High")
        rows = [got["details"][str(e["id"])]["rows"][0] for e in got["events"] if e["k"] == "labitem"]
        self.assertEqual([r[3] for r in rows], ["3.5-5.1", ""], "the FHIR file's lab day (its row as sent again, #869) and the spreadsheet's")
        self.assertEqual(rowless(got), [], "every result with its row in its own import's lab day")

    def test_a_stored_series_of_odd_shapes(self):
        """(0.3.0 security pass) a series stored before importers.check refused odd shapes ("reported": [..], a name
        given as a list): each later import of the format's review, of a series keyed by a LOINC code, failed. It's
        read as having no such name."""
        pid = self.profile("Odd shapes")
        pt = [["2025-06-10T08:30:00", 95, 70, 99, "", "95"]]
        odd = {"Glucose": {"reported": ["GLU"]}, "Sodium": {"name": ["Sodium"]}, "Potassium": {"reported": {"a": 1}},
               "Iron": {"txt": 5}}
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, {"events": [], "details": {}, "costs": [],
                                        "labs": [{"name": n, "unit": "mg/dL", "txt": [], "pts": pt} for n in odd]}, "upload", fmt="sanguity")
                for r in db.execute("SELECT id, body FROM series WHERE profile_id=?", (pid,)).fetchall():
                    b = records._dec(r["body"])
                    db.execute("UPDATE series SET body=? WHERE id=?", (records._enc({**b, **odd[b["name"]]}), r["id"]))
                records._bump(db, pid)
            data = {"events": [], "details": {}, "costs": [],
                    "labs": [{"name": "Glucose", "key": "loinc:2345-7", "unit": "mg/dL", "txt": [], "pts": pt}]}
            dups = preview.find(db, pid, "sanguity", data)
            self.assertIsInstance(dups, dict)
            ids = [r[0] for r in db.execute("SELECT id FROM series WHERE profile_id=?", (pid,))]
            self.assertEqual(len(records.series_points(db, pid, ids)[0]), len(odd), "a txt that isn't a list read as none")
            got = records.series_results(db, pid, ids)
            self.assertEqual(sorted({b["name"] for _, _, _, b, _ in got}), sorted(odd))
            self.assertTrue(all(isinstance(b.get("reported"), (str, type(None))) for _, _, _, b, _ in got))
        finally:
            db.close()

    def test_a_result_sent_again_is_updated_in_place(self):   # #869
        """The same record sent again by its source, amended (tests/ranges_matrix.py's RESENT: a FHIR file's report and
        results on their own, then again with a range corrected and a Low taken back, a range given, a flag changed), is
        that result: updated in place, range and flag, its drawer row with it, never a copy. The second upload added a
        copy of each (one result shown twice, or read as one with the old one's flag), its lab day's rows reading the old
        point's flag beside the new range. Its review says so ("updates"), its save counts them ("updated") in an import
        to undo, each row's flag is its result's, the same file again is all duplicates, and Undo puts back what was."""
        pid = self.profile("Sent again")
        first, second = (dict([M.resent(k)]) for k in (0, 1))
        self.assertEqual(self.save(pid, self.previewed(pid, first)[0])["state"], "done")
        before, n = assembled(pid), count(pid)
        j, _ = self.previewed(pid, second)
        self.assertEqual({k: j["duplicates"].get(k, 0) for k in M.RESENT_HERE}, M.RESENT_HERE, j["duplicates"])
        self.assertEqual((j["new"], j["counts"]["results"], j["duplicates"]["kinds"], j["possible"]), (True, 0, {"lab": 1}, []), "nothing added: updated")
        done = self.save(pid, j)
        self.assertEqual((done["state"], done["counts"].get("updated")), ("done", M.RESENT_HERE["updates"]), done)
        self.assertEqual({k: v for k, v in count(pid).items() if k != "imports"}, {k: v for k, v in n.items() if k != "imports"}, "no rows added")
        got = assembled(pid)
        pts = {s["name"]: s["pts"] for s in got["labs"]}
        self.assertEqual({k: [[p[4], p[2], p[3], *filter(None, p[7:8])] for p in v] for k, v in pts.items()},
                         {n: v for (n, _), v in M.RESENT_SEEN.items()}, "one result each, as sent now (a bound's edge too)")
        drawer, printed = crossmatch._rows(got), [n for n, _ in M.RESENT_DAYS[(1, M.RESENT_BACK)]]
        for s in got["labs"]:
            for p in s["pts"]:
                eid, r = crossmatch._row_of(drawer, s, p)
                row = got["details"][str(eid)]["rows"][r]
                self.assertEqual((ranges.read_flag(row[4], p[1], p[2], p[3], p[5]), row[3]), (p[4], M.RESENT_RANGES[printed.index(row[0])]),
                                 f"{s['name']}: its row and its result agree")
        j, _ = self.previewed(pid, second)   # the same again: nothing it says isn't here now
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("updates")), (False, M.RESENT_HERE["updates"], 0), j["duplicates"])
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        after = assembled(pid)
        self.assertEqual(({s["name"]: s["pts"] for s in after["labs"]}, after["details"]), ({s["name"]: s["pts"] for s in before["labs"]}, before["details"]),
                         "undone: its results and rows as they were")

    def test_a_record_its_source_changed_is_updated_whatever_its_kind(self):   # #920
        """A portal's FHIR export uploaded, then its next one after the doctor stopped a medication and resolved a problem
        (the same MedicationRequest and Condition, changed); an insurer's claims spreadsheet, then the next month's with a
        pending claim processed (the same claim number, you owe $45 now). Each was left out as "already here": the
        medication still current, the problem Active, the Costs row Pending at $0. Now each is updated in place, said in
        the review by kind ("changed", not among the duplicates skipped), counted once saved ("changed") in an import to
        undo; the same file again is all duplicates, and Undo puts back what each said."""
        def bundle(*resources):
            return json.dumps({"resourceType": "Bundle", "type": "collection",
                               "entry": [{"fullUrl": f"https://portal.example/fhir/{r['resourceType']}/{r['id']}", "resource": r} for r in resources]})
        status = lambda code: {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": code}]}   # noqa: E731
        pat = {"resourceType": "Patient", "id": "p1", "name": [{"family": "Example", "given": ["Pat"]}], "birthDate": "1980-02-02"}
        med = {"resourceType": "MedicationRequest", "id": "mr-1", "status": "active", "intent": "order", "subject": {"reference": "Patient/p1"},
               "medicationCodeableConcept": {"text": "Metoprolol succinate 25 mg tablet"}, "authoredOn": "2026-03-01",
               "dosageInstruction": [{"text": "1 tablet daily"}]}
        cond = {"resourceType": "Condition", "id": "c-1", "subject": {"reference": "Patient/p1"}, "code": {"text": "Atrial fibrillation"},
                "clinicalStatus": status("active"), "onsetDateTime": "2026-02-20", "recordedDate": "2026-02-20"}
        head = "Claim Number,Date of Service,Provider,Description,Amount Billed,Plan Paid,You Owe,Claim Status,Insurer\n"
        claim = lambda paid, owe, st: f"C-1001,2026-09-28,Lakeside Family Medicine (fictional),Office visit,180.00,{paid},{owe},{st},Example Health Plan (fictional)\n"   # noqa: E731
        lab = "C-1000,2026-09-02,Lakeside Family Medicine (fictional),Lab work,90.00,70.00,20.00,Processed,Example Health Plan (fictional)\n"
        cases = {"fhir": ({"portal-2026-03.json": bundle(pat, med, cond)},
                          {"portal-2026-11.json": bundle(pat, {**med, "status": "stopped"},
                                                         {**cond, "clinicalStatus": status("resolved"), "abatementDateTime": "2026-10-15"})},
                          {"med": 1, "problem": 1}),
                 "claims": ({"claims-2026-10.csv": head + claim("0.00", "0.00", "Pending") + lab},
                            {"claims-2026-11.csv": head + claim("120.00", "45.00", "Processed") + lab}, {"claim": 1})}

        def said(d):
            meds = [(m["name"], m["spans"][-1]["open"], m["spans"][-1]["status"]) for m in d.get("medications") or []]
            probs = [(x.get("name"), x.get("status")) for x in d.get("problems") or []]
            return meds, probs, [(c["title"], c["paid"], c["owe"], c["status"]) for c in d.get("costs") or []]

        for name, (first, second, kinds) in cases.items():
            with self.subTest(name):
                pid = self.profile(f"Changed at the source, {name}")
                self.assertEqual(self.save(pid, self.previewed(pid, first)[0])["state"], "done")
                before, n = said(assembled(pid)), count(pid)
                j, _ = self.previewed(pid, second)
                self.assertEqual((j["new"], {k: j["duplicates"]["changed"][k] for k in ("n", "kinds")}), (True, {"n": sum(kinds.values()), "kinds": kinds}), j["duplicates"])
                self.assertFalse([x for x in j["duplicates"]["items"] if x["title"] in ("Metoprolol succinate 25 mg tablet", "Atrial fibrillation", "Office visit")],
                                 "not among the duplicates skipped")
                done = self.save(pid, j)
                self.assertEqual((done["state"], done["counts"].get("changed")), ("done", sum(kinds.values())), done)
                self.assertEqual({k: v for k, v in count(pid).items() if k != "imports"}, {k: v for k, v in n.items() if k != "imports"}, "nothing added")
                after = said(assembled(pid))
                if name == "fhir":
                    self.assertEqual(after[:2], ([("Metoprolol succinate 25 mg tablet", False, "Stopped")], [("Atrial fibrillation", "Resolved")]),
                                     "the medication stopped, the problem resolved")
                else:
                    self.assertEqual(sorted(after[2]), [("Lab work", 70.0, 20.0, "Processed"), ("Office visit", 120.0, 45.0, "Processed")],
                                     "the claim processed, its Costs row with it")
                j2, _ = self.previewed(pid, second)   # the same again: nothing it says isn't here now
                self.assertEqual((j2["new"], j2["duplicates"]["changed"]["n"]), (False, 0), j2["duplicates"])
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{j2['id']}/discard", headers=H).status_code, 200)
                r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(said(assembled(pid)), before, "undone: each as it was")

    def test_a_medication_its_source_renames_keeps_what_hangs_on_it(self):   # #960
        """A portal's export, then its next one naming the same MedicationRequest another way (Lisinopril, then Prinivil:
        #920 updates it in place). A medication's reminders, doses and the side effects linked to it hang on its key,
        its shown name's leading words, so the rename took the key with it and left them on "lisinopril", a medication
        no longer there: the reminder gone from the calendar feed, the doses from its log. Now what hangs on it goes
        with it in the same save, as a person's rename takes it (#954); undoing the import puts each back. A listing the
        person renamed (Zestril) keeps its name, and what hangs on it stays."""
        from datetime import date
        from server import journal, med_reminders
        P = lambda pid: f"/api/profiles/{pid}"   # noqa: E731

        def bundle(name, text, at):
            med = {"resourceType": "MedicationRequest", "id": "mr-1", "status": "active", "intent": "order", "subject": {"reference": "Patient/p1"},
                   "medicationCodeableConcept": {"text": text}, "authoredOn": "2026-03-01", "dosageInstruction": [{"text": "1 tablet daily"}],
                   "meta": {"lastUpdated": at}}
            other = {**med, "id": "mr-2", "medicationCodeableConcept": {"text": "Metformin 500 mg tablet"}, "meta": {"lastUpdated": "2026-03-01T10:00:00Z"}}
            pat = {"resourceType": "Patient", "id": "p1", "name": [{"family": "Example", "given": ["Pat"]}], "birthDate": "1980-02-02"}
            return {name: json.dumps({"resourceType": "Bundle", "type": "collection",
                                      "entry": [{"fullUrl": f"https://portal.example/fhir/{r['resourceType']}/{r['id']}", "resource": r} for r in (pat, med, other)]})}

        def state(pid):
            d = self.robin.get(P(pid) + "/data").json()
            db = dbm.connect()
            try:
                feed = len(med_reminders.feed_events(db, pid, False, date(2026, 11, 20))[0])
                side = [e["med"] for e in journal.listing(db, pid) if e.get("med")]
            finally:
                db.close()
            return (sorted(m["key"] for m in d["medications"]), [r["med"] for r in d.get("reminders") or []],
                    [x["med"] for x in d.get("doses") or []], feed, side)

        pid = self.profile("A medication renamed at its source")
        self.assertEqual(self.save(pid, self.previewed(pid, bundle("portal-2026-03.json", "Lisinopril 10 mg tablet", "2026-03-01T10:00:00Z"))[0])["state"], "done")
        r = self.robin.post(P(pid) + "/medications/reminders", headers=H, json={"med": "lisinopril", "times": ["08:00"],
                            "days": ["mo", "tu", "we", "th", "fr", "sa", "su"], "start": "2026-11-01", "tz": "America/New_York"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.robin.post(P(pid) + "/medications/doses", headers=H, json={"med": "lisinopril", "t": "2026-11-02T08:05", "status": "taken"}).status_code, 201)
        r = self.robin.post(P(pid) + "/journal", headers=H, json={"kind": "side_effect", "t": "2026-11-02", "title": "Dry cough", "severity": 3,
                                                                  "med": "Lisinopril 10 mg tablet"})
        self.assertEqual(r.status_code, 201, r.text)
        before = state(pid)
        self.assertEqual(before, (["lisinopril", "metformin"], ["lisinopril"], ["lisinopril"], 1, ["Lisinopril 10 mg tablet"]))
        renamed = bundle("portal-2026-11.json", "Prinivil 10 mg tablet", "2026-11-01T10:00:00Z")
        j, _ = self.previewed(pid, renamed)
        self.assertEqual({k: j["duplicates"]["changed"][k] for k in ("n", "kinds")}, {"n": 1, "kinds": {"med": 1}})
        done = self.save(pid, j)
        self.assertEqual((done["state"], done["counts"].get("changed")), ("done", 1), done)
        self.assertEqual(state(pid), (["metformin", "prinivil"], ["prinivil"], ["prinivil"], 1, ["Prinivil 10 mg tablet"]),
                         "its reminder, dose and side effect with it")
        r = self.robin.post(P(pid) + f"/imports/{done['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(state(pid), before, "undone: each back on Lisinopril")

        # renamed by the person first: its name is theirs, so the source's rename moves nothing
        eid = next(e["id"] for e in self.robin.get(P(pid) + "/data").json()["events"] if e["k"] == "med" and e["title"].startswith("Lisinopril"))
        self.assertEqual(self.robin.post(P(pid) + "/edits", headers=H, json={"event": eid, "action": "rename", "title": "Zestril 10 mg tablet"}).status_code, 201)
        mine = state(pid)
        self.assertEqual(mine[:3], (["metformin", "zestril"], ["zestril"], ["zestril"]))
        self.assertEqual(self.save(pid, self.previewed(pid, renamed)[0])["state"], "done")
        self.assertEqual(state(pid), mine, "the person's name kept, and what hangs on it")

    def test_a_later_file_without_an_allergys_note_takes_it_away(self):   # #2140
        """An allergy that says none is known is listed for its note: a portal's later file of the same record, without it, corrects that; the older
        file loaded again doesn't bring it back. Card, summary and the page's rows say the note while it's there."""
        from test_importer_ccda import VALUE, document, med
        base = "https://hospital-a.example/fhir"

        def fhir_file(name, note, at):
            r = {"resourceType": "AllergyIntolerance", "id": "a1", "meta": {"lastUpdated": at}, "code": {"text": "No Known Allergies"},
                 "patient": {"reference": "Patient/1"}, **({"note": [{"text": note}]} if note else {})}
            return {name: json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"fullUrl": f"{base}/AllergyIntolerance/a1", "resource": r}]})}

        def ccda_file(name, note, made):
            comment = f'<entryRelationship typeCode="SUBJ"><act><code code="48767-8"/><text>{note}</text></act></entryRelationship>' if note else ""
            entry = ('<entry><act classCode="ACT" moodCode="EVN"><id root="1.2" extension="c"/><statusCode code="active"/><entryRelationship typeCode="SUBJ">'
                     f'<observation classCode="OBS" moodCode="EVN" negationInd="true">{VALUE}{comment}</observation></entryRelationship></act></entry>')
            return {name: document(("48765-2", "Allergies", entry), ("10160-0", "Medications", med("Loratadine", made, "one daily", ext="m")), made=made)}   # (a date to tell its age by)

        said = "Hives with penicillin"
        for how, old, new in (("FHIR", fhir_file("old.json", said, "2026-03-01T10:00:00Z"), fhir_file("new.json", None, "2026-05-01T10:00:00Z")),
                              ("C-CDA", ccda_file("old.xml", said, "20260301"), ccda_file("new.xml", None, "20260501"))):
            with self.subTest(how):
                pid = self.profile(f"A corrected allergy, {how}")
                listed = lambda: [(a["name"], a.get("note")) for a in problems.allergies(assembled(pid))[0]]   # noqa: E731
                self.assertEqual(self.save(pid, self.previewed(pid, old)[0])["state"], "done")
                (name, note), = listed()
                self.assertEqual(note, said)
                line = f"{name} (noted: {said})"
                card = self.robin.get(f"/api/profiles/{pid}/emergency").json()
                self.assertIn(line, [x["text"] for x in card["suggestions"] if x["section"] == "allergies"])
                r = self.robin.post(f"/api/profiles/{pid}/summary/preview", json={"appointment": None, "sections": ["allergies"], "since": "2026-01-01"}, headers=H)
                self.assertEqual([x["name"] for x in r.json()["allergies"]["rows"]], [line], r.text)
                self.assertEqual([p.get("noted") for p in self.robin.get(f"/api/profiles/{pid}/data").json()["problems"]], [said])
                self.assertEqual(self.save(pid, self.previewed(pid, new)[0])["state"], "done")
                self.assertEqual(listed(), [])
                self.save(pid, self.previewed(pid, {"again-" + k: v for k, v in old.items()})[0])
                self.assertEqual(listed(), [], "the older file again")

    def test_only_a_file_known_to_be_newer_takes_an_allergys_words_away(self):   # #2140
        """The note, reactions, severity and criticality of one that says none is known go only when the file that leaves them out is known to be the
        newer: by lastUpdated, or a C-CDA document's own date. Where that can't be told, what's here stays."""
        from test_importer_ccda import VALUE, document
        base = "https://hospital-a.example/fhir"

        def fhir_file(name, more, at=None):
            r = {"resourceType": "AllergyIntolerance", "id": "a1", "code": {"text": "No Known Allergies"}, "patient": {"reference": "Patient/1"},
                 **({"meta": {"lastUpdated": at}} if at else {}), **more}
            return {name: json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"fullUrl": f"{base}/AllergyIntolerance/a1", "resource": r}]})}

        def ccda_file(name, note, made):
            comment = f'<entryRelationship typeCode="SUBJ"><act><code code="48767-8"/><text>{note}</text></act></entryRelationship>' if note else ""
            entry = ('<entry><act classCode="ACT" moodCode="EVN"><id root="1.2" extension="c"/><statusCode code="active"/><entryRelationship typeCode="SUBJ">'
                     f'<observation classCode="OBS" moodCode="EVN" negationInd="true">{VALUE}{comment}</observation></entryRelationship></act></entry>')
            return {name: document(("48765-2", "Allergies", entry), made=made)}

        listed = lambda pid: [(a["reactions"], a["severity"], a["criticality"], a.get("note")) for a in problems.allergies(assembled(pid))[0]]   # noqa: E731
        more = {"note": [{"text": "rash"}], "reaction": [{"manifestation": [{"text": "Hives"}], "severity": "severe"}], "criticality": "high"}
        had = [(["Hives"], "Severe", "High", "rash")]
        for how, old, new, want in (
                ("FHIR, newer", fhir_file("old.json", more, "2026-03-01T10:00:00Z"), fhir_file("new.json", {}, "2026-05-01T10:00:00Z"), []),
                ("FHIR, age unknown", fhir_file("old.json", more), fhir_file("new.json", {}), had),
                ("FHIR, one undated", fhir_file("old.json", more, "2026-03-01T10:00:00Z"), fhir_file("new.json", {}), had),
                ("C-CDA, newer", ccda_file("old.xml", "rash", "20260301"), ccda_file("new.xml", None, "20260501"), []),
                ("C-CDA, same day", ccda_file("old.xml", "rash", "20260301"), ccda_file("new.xml", None, "20260301"), [([], "", "", "rash")])):
            with self.subTest(how):
                pid = self.profile(f"Known newer, {how}")
                self.assertEqual(self.save(pid, self.previewed(pid, old)[0])["state"], "done")
                self.assertTrue(listed(pid))
                self.save(pid, self.previewed(pid, new)[0])
                self.assertEqual(listed(pid), want)
                if not want:
                    self.save(pid, self.previewed(pid, {"again-" + k: v for k, v in old.items()})[0])
                    self.assertEqual(listed(pid), [], "the older file again")

    def test_an_allergy_now_said_to_be_none_known_keeps_what_it_had(self):   # #2140
        """Penicillin, then a newer file saying "NKDA" under the same id: the reaction and severity recorded stay."""
        pid = self.profile("Penicillin then NKDA")
        for words, at, more in (("Penicillin", "2026-03-01", {"reaction": [{"manifestation": [{"text": "Hives"}], "severity": "severe"}]}),
                                ("NKDA", "2026-05-01", {})):
            r = {"resourceType": "AllergyIntolerance", "id": "a1", "code": {"text": words}, "patient": {"reference": "Patient/1"},
                 "meta": {"lastUpdated": at + "T10:00:00Z"}, **more}
            f = {f"{at}.json": json.dumps({"resourceType": "Bundle", "type": "collection",
                                           "entry": [{"fullUrl": "https://hospital-a.example/fhir/AllergyIntolerance/a1", "resource": r}]})}
            self.assertEqual(self.save(pid, self.previewed(pid, f)[0])["state"], "done")
        self.assertEqual([(a["reactions"], a["severity"]) for a in problems.allergies(assembled(pid))[0]], [(["Hives"], "Severe")])

    def test_a_record_is_updated_only_by_its_own_source_and_never_by_an_older_or_smaller_file(self):   # #955
        """#920 updates a record in place when its source sends it again saying something else, and took any difference
        for a change: another portal's export with the same plain FHIR ids (fhir:<type>/<id>) put clinic B's medication
        and problem in place of hospital A's; November's export, then March's, put the medication stopped since and the
        problem resolved since back to Active; a smaller export of the same portal (the visit alone, without the
        Practitioner, Location and Condition it names) wiped the visit's who, where and diagnosis to "". And the review
        said only how many of each kind. Now a record is updated only from its own server (its VER, the FHIR importer's),
        never from an older version (its meta.lastUpdated where given, else the date of the upload it came in: a FHIR
        bundle's timestamp, else the latest date it holds), never emptying a field the upload leaves out, and the review
        names each record it would change and what changes ("changed": "items"), each with a box to leave it out ("x:"
        refs, sent with the duplicates kept)."""
        status = lambda code: {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": code}]}   # noqa: E731
        pat = {"resourceType": "Patient", "id": "1", "name": [{"family": "Example", "given": ["Pat"]}], "birthDate": "1980-02-02"}

        def med(mid, text, st="active", at=None):
            return {"resourceType": "MedicationRequest", "id": mid, "status": st, "intent": "order", "subject": {"reference": "Patient/1"},
                    "medicationCodeableConcept": {"text": text}, "authoredOn": "2026-03-01", "dosageInstruction": [{"text": "1 tablet daily"}],
                    **({"meta": {"lastUpdated": at}} if at else {})}

        def cond(cid, text, st="active", at=None):
            return {"resourceType": "Condition", "id": cid, "subject": {"reference": "Patient/1"}, "code": {"text": text},
                    "clinicalStatus": status(st), "onsetDateTime": "2026-02-20", **({"meta": {"lastUpdated": at}} if at else {})}

        def bundle(name, base, *rs, made=None):
            return {name: json.dumps({"resourceType": "Bundle", "type": "collection", **({"timestamp": made} if made else {}),
                                      "entry": [{"fullUrl": f"{base}/{r['resourceType']}/{r['id']}", "resource": r} for r in rs]})}

        def said(pid):
            d = assembled(pid)
            self.assertEqual(rowless(d), [])
            self.assertFalse([x for x in d["events"] + (d.get("problems") or []) if "ver" in x], "a record's version kept, never served")
            return ([(m["name"], m["spans"][-1]["status"]) for m in d.get("medications") or []], [(p["name"], p["status"]) for p in d.get("problems") or []])

        def again(pid, first, second, changed):   # first saved, second reviewed: its changes ("n", "kinds") -> the review
            self.assertEqual(self.save(pid, self.previewed(pid, first)[0])["state"], "done")
            j, _ = self.previewed(pid, second)
            self.assertEqual({k: j["duplicates"]["changed"][k] for k in ("n", "kinds")}, changed, j["duplicates"])
            return j
        a = "https://hospital-a.example/fhir"
        # another portal's export with the same plain ids: not the same records, hospital A's left as they were
        pid = self.profile("Two portals, the same ids")
        j = again(pid, bundle("hospital-a.json", a, pat, med("1", "Metformin 500 mg tablet"), cond("1", "Type 2 diabetes")),
                  bundle("clinic-b.json", "https://clinic-b.example/fhir", pat, med("1", "Lisinopril 10 mg tablet", "stopped"), cond("1", "Hypertension", "resolved")),
                  {"n": 0, "kinds": {}})
        self.assertEqual(said(pid), ([("Metformin 500 mg tablet", "Active")], [("Type 2 diabetes", "Active")]), "hospital A's as they were")
        # an older version: by lastUpdated, then by the date of the upload (a bundle's timestamp; else the latest it holds)
        nov, mar = ([med("mr-1", "Metoprolol 25 mg tablet", "stopped"), cond("c-1", "Atrial fibrillation", "resolved")],
                    [med("mr-1", "Metoprolol 25 mg tablet"), cond("c-1", "Atrial fibrillation")])
        visit = lambda day: {"resourceType": "Encounter", "id": f"e-{day}", "status": "finished", "class": {"code": "AMB"}, "type": [{"text": "Office visit"}],   # noqa: E731
                             "subject": {"reference": "Patient/1"}, "period": {"start": f"{day}T09:00:00"}}
        stamped = lambda rs, at: [{**r, "meta": {"lastUpdated": at}} for r in rs]   # noqa: E731
        older = {"its lastUpdated": (stamped(nov, "2026-11-02T10:00:00Z"), stamped(mar, "2026-03-05T10:00:00Z"), {}, {}),
                 "its bundle's timestamp": (nov, mar, {"made": "2026-11-20T08:00:00Z"}, {"made": "2026-03-10T08:00:00Z"}),
                 "the latest it holds": (nov + [visit("2026-11-05")], mar + [visit("2026-03-01")], {}, {})}
        for how, (n, m, made_n, made_m) in older.items():
            with self.subTest(older=how):
                pid = self.profile(f"An older file, {how}")
                again(pid, bundle("portal-2026-11.json", a, pat, *n, **made_n), bundle("portal-2026-03.json", a, pat, *m, **made_m), {"n": 0, "kinds": {}})
                self.assertEqual(said(pid), ([("Metoprolol 25 mg tablet", "Stopped")], [("Atrial fibrillation", "Resolved")]), "November's as it was")
                pid = self.profile(f"A newer file, {how}")   # the other way round: updated, as #920 has it
                j = again(pid, bundle("portal-2026-03.json", a, pat, *m, **made_m), bundle("portal-2026-11.json", a, pat, *n, **made_n),
                          {"n": 2, "kinds": {"med": 1, "problem": 1}})
                self.assertEqual(self.save(pid, j)["counts"].get("changed"), 2)
                self.assertEqual(said(pid), ([("Metoprolol 25 mg tablet", "Stopped")], [("Atrial fibrillation", "Resolved")]), "November's")
        # a smaller export of the same portal: the visit alone, without whom and where it names; then with its type changed
        pr = {"resourceType": "Practitioner", "id": "pr-1", "name": [{"family": "Okafor", "given": ["Ada"], "prefix": ["Dr."]}]}
        loc = {"resourceType": "Location", "id": "l-1", "name": "Lakeside Family Medicine (fictional)"}
        enc = {**visit("2026-05-04"), "id": "e-1", "participant": [{"individual": {"reference": "Practitioner/pr-1"}}],
               "location": [{"location": {"reference": "Location/l-1"}}], "diagnosis": [{"condition": {"reference": "Condition/c-9"}}]}

        def seen(pid):
            d = assembled(pid)
            return [(e["title"], e.get("sub"), {k: d["details"][str(e["id"])].get(k) for k in ("who", "where", "dx")}) for e in d["events"] if e["k"] == "visit"]
        pid = self.profile("A smaller file")
        whole = ("Dr. Ada Okafor · Lakeside Family Medicine (fictional)", {"who": "Dr. Ada Okafor", "where": "Lakeside Family Medicine (fictional)", "dx": "Seasonal allergic rhinitis"})
        j = again(pid, bundle("everything.json", a, pat, pr, loc, cond("c-9", "Seasonal allergic rhinitis"), enc), bundle("visits-may.json", a, pat, enc), {"n": 0, "kinds": {}})
        self.assertFalse(j["new"], "nothing it says that isn't here")
        self.assertEqual(seen(pid), [("Office visit", *whole)], "its who, where and diagnosis as they were")
        j, _ = self.previewed(pid, bundle("visits-may.json", a, pat, {**enc, "type": [{"text": "Follow-up visit"}]}))
        self.assertEqual([(x["kind"], x["title"], x["what"]) for x in j["duplicates"]["changed"]["items"]],
                         [("visit", "Follow-up visit", [["title", "Office visit", "Follow-up visit"]])], "named, with what changes")
        self.save(pid, j)
        self.assertEqual(seen(pid), [("Follow-up visit", *whole)], "updated, what the file leaves out kept")
        # the review names each, with what changes, and one ticked is left out
        pid = self.profile("One left out")
        j = again(pid, bundle("portal-2026-03.json", a, pat, *mar), bundle("portal-2026-11.json", a, pat, *nov), {"n": 2, "kinds": {"med": 1, "problem": 1}})
        items = j["duplicates"]["changed"]["items"]
        self.assertEqual([(x["kind"], x["title"], x["what"]) for x in items],
                         [("med", "Metoprolol 25 mg tablet", [["status", "Active", "Stopped"]]), ("problem", "Atrial fibrillation", [["status", "Active", "Resolved"]])])
        self.assertTrue(all(x["ref"].startswith("x:") for x in items), items)
        done = self.save(pid, j, keep=[items[0]["ref"]])
        self.assertEqual((done["state"], done["counts"].get("changed")), ("done", 1), done)
        self.assertEqual(said(pid), ([("Metoprolol 25 mg tablet", "Active")], [("Atrial fibrillation", "Resolved")]), "the medication left as it was")

    def test_a_later_apple_health_export_stops_a_medicine_and_resolves_a_problem(self):
        """An iPhone's Health Records name no server, so a record here was never updated by a later export: a medicine
        stopped since stayed Active, and a problem resolved since too. Now one id with the same name and date is one
        record where neither says a server; an export made earlier (its ExportDate) still puts nothing back, and another
        portal's record that happens to have the id, by its name or date, is left as it was."""
        first = folder_files(os.path.join(FIX, "apple-health", "health-records"))
        med, cond, xml = (next(k for k in first if k.endswith(n)) for n in ("MedicationRequest-FICT4.json", "Condition-FICT3.json", "/export.xml"))

        def later(name=None, day="2025-05-21"):
            m, c = json.loads(first[med]), json.loads(first[cond])
            m.update(status="stopped", authoredOn=day)
            m["medicationCodeableConcept"]["text"] = name or m["medicationCodeableConcept"]["text"]
            c["clinicalStatus"] = {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "resolved"}]}
            return {**first, med: json.dumps(m), cond: json.dumps(c),
                    xml: first[xml].replace(b'<ExportDate value="2025-06-02', b'<ExportDate value="2025-08-20')}

        def said(pid):
            d = assembled(pid)
            return ([(m["name"], m["spans"][-1]["status"]) for m in d["medications"]],
                    [(p["name"], p["status"]) for p in d["problems"] if p["type"] != "Allergy"])
        now, before = ([("Metformin 500 mg tablet", "Stopped")], [("Prediabetes", "Resolved")]), ([("Metformin 500 mg tablet", "Active")], [("Prediabetes", "Active")])
        pid = self.profile("Two Apple Health exports")
        self.assertEqual(self.save(pid, self.previewed(pid, first)[0])["state"], "done")
        self.assertEqual(said(pid), before)
        j, _ = self.previewed(pid, later())
        self.assertEqual({k: j["duplicates"]["changed"][k] for k in ("n", "kinds")}, {"n": 2, "kinds": {"med": 1, "problem": 1}}, j["duplicates"])
        self.assertEqual(self.save(pid, j)["counts"].get("changed"), 2)
        self.assertEqual(said(pid), now)
        j, _ = self.previewed(pid, first)   # June's export again, after August's: both hold the same latest record
        self.assertEqual(j["duplicates"]["changed"]["n"], 0, j["duplicates"])
        for other in ({"name": "Lisinopril 10 mg tablet"}, {"day": "2024-01-05"}):
            with self.subTest(other=other):
                pid = self.profile(f"Another portal's id, {list(other)[0]}")
                self.save(pid, self.previewed(pid, first)[0])
                j, _ = self.previewed(pid, later(**other))
                self.assertEqual(j["duplicates"]["changed"]["kinds"], {"problem": 1}, "the medicine isn't the one here")

    def test_an_older_apple_health_export_never_puts_back_a_record_saved_before_exports_were_dated(self):
        """A record saved before its export's own date was kept has only the latest day that export held, before any
        export's date: June's export, added after August's, offered to turn Stopped and Resolved back to Active. Where it
        can't be told which is newer, the record stays as it is; an export made since the record was saved is newer."""
        first = folder_files(os.path.join(FIX, "apple-health", "health-records"))
        med, cond, xml = (next(k for k in first if k.endswith(n)) for n in ("MedicationRequest-FICT4.json", "Condition-FICT3.json", "/export.xml"))

        def made(over, day=None):
            m, c = json.loads(first[med]), json.loads(first[cond])
            m["status"], c["clinicalStatus"] = ("stopped", "resolved") if over else ("active", "active")
            files = {**first, med: json.dumps(m), cond: json.dumps(c)}
            return {**files, xml: first[xml].replace(b'"2025-06-02 ', b'"%s ' % day.encode())} if day else {k: v for k, v in files.items() if k != xml}
        now = time.time()
        soon, months = (time.strftime("%Y-%m-%d", time.gmtime(now + d * 86400)) for d in (2, 90))

        def then(name, saved, *later, undated=True):
            """saved, as before exports were dated, then each of later: how many changes each offers, then what's here."""
            pid, n = self.profile(name), []
            with mock.patch.object(preview, "dated", (lambda data, day: None) if undated else preview.dated):   # weakened: saved as a version before this one did, with no date of the export
                self.save(pid, self.previewed(pid, saved)[0])
            for files in later:
                j, _ = self.previewed(pid, files)
                n.append(j["duplicates"]["changed"]["n"])
                if n[-1]:
                    self.save(pid, j)
            d = assembled(pid)
            return n, [m["spans"][-1]["status"] for m in d["medications"]] + [p["status"] for p in d["problems"] if p["type"] != "Allergy"]
        over, on = ["Stopped", "Resolved"], ["Active", "Active"]
        self.assertEqual(then("Stopped, then an older export", made(True, "2025-08-20"), made(False, "2025-06-02")), ([0], over))
        self.assertEqual(then("Neither says when it was made", made(True), made(False), undated=False), ([0], over))
        self.assertEqual(then("Active, then one made since", made(False, "2025-06-02"), made(True, soon), made(False, "2025-06-02")), ([2, 0], over))
        self.assertEqual(then("Started again", made(True, "2025-08-20"), made(False, months), undated=False), ([2], on))

    def test_a_visits_file_by_itself_and_its_mychart_export_are_one_of_each(self):
        """The visit record a person added by itself, the only way to get these before, then the whole MyChart export
        (and the other way round): its medicines, problems, allergies, vaccines and family history were there twice,
        each importer naming the same entry another way."""
        def record(day, warfarin, asthma):
            meds = [V.med("Aspirin 81 mg", "20250110", i="m2")] + ([V.med("Warfarin 5 mg tablet", "20250110", "1 daily", i="m1")] if warfarin else [])
            return V.visit(day, V.meds(*meds), V.problems(V.problem("Asthma", "20200101", asthma, i="p1")), V.allergies(V.allergy("Penicillin", "20200101", i="a1")),
                           V.vaccines(V.vaccine("Flu", "20251002", i="i1")), V.family(V.relative("MTH", ["Stroke"], i="f1")))
        march, june = record("20260314", True, "active"), record("20260614", False, "completed")
        export = folder_files(os.path.join(FIX, "epic-mychart", "willowbrook-export"))
        whole = {**export, "visit-records/v1.xml": march, "visit-records/v2.xml": june}

        def said(pid):
            d = assembled(pid)
            return (sorted((m["name"], len(m["spans"]), m["spans"][-1]["status"], m["spans"][-1]["open"]) for m in d["medications"]),
                    sorted((p["name"], p["status"]) for p in d["problems"]), [e["title"] for e in d["events"] if e["k"] == "immunization"],
                    [f["relation"] for f in d["familyHistory"]], [m["name"] for m in summary._medications(d, "2026-12-20")])
        end = ([("Aspirin 81 mg", 1, "Active", True), ("Warfarin 5 mg tablet", 1, "Last on a visit's list 2026-03-14", False)],
               [("Allergy: Penicillin", "Active"), ("Asthma", "Resolved")], ["Flu"], ["Mother"], ["Aspirin 81 mg"])
        for name, steps, changed in (("March's file, then the export", ({"v.xml": march}, whole, whole), [0, 2, 0]),
                                     ("June's file, then the export", ({"v.xml": june}, whole), [0, 0]),
                                     ("the export, then March's file", (whole, {"v.xml": march}, whole), [0, 0, 0]),
                                     ("the export, then June's file", (whole, {"v.xml": june}), [0, 0])):
            with self.subTest(name):
                pid, n = self.profile(name), []
                for files in steps:
                    j, _ = self.previewed(pid, files)
                    n.append(j["duplicates"]["changed"]["n"])
                    self.save(pid, j)
                self.assertEqual((n, said(pid)), (changed, end))

    def test_a_medicine_without_an_id_listed_again_is_current(self):
        """Last on March's list, then listed again in September: without an id of its own it was taken for the record
        already here, so it stayed off the card and nothing was said."""
        def record(day, warfarin):
            aspirin = V.med("Aspirin 81 mg", "20250110")
            return V.visit(day, V.meds(aspirin, V.med("Warfarin 5 mg tablet", "20250110", "1 daily")) if warfarin else V.meds(aspirin))
        march, june, september = record("20260314", True), record("20260614", False), record("20260914", True)
        export = folder_files(os.path.join(FIX, "epic-mychart", "willowbrook-export"))
        first = {**export, "visit-records/v1.xml": march, "visit-records/v2.xml": june}
        then = {**first, "visit-records/v3.xml": september}
        both, one = ["Aspirin 81 mg", "Warfarin 5 mg tablet"], ["Aspirin 81 mg"]
        for name, steps in (("the newer export", ((first, one), (then, both), (then, both))), ("September's file", ((first, one), ({"v.xml": september}, both))),
                            ("June's file first", (({"v.xml": june}, one), (first, one), (then, both))), ("the older export after", ((then, both), (first, both)))):
            with self.subTest(name):
                pid = self.profile(name)
                for n, (files, current) in enumerate(steps):
                    self.save(pid, self.previewed(pid, files)[0])
                    self.assertEqual(sorted(m["name"] for m in summary._medications(assembled(pid), "2026-12-20")), current, n)

    def test_two_health_systems_with_one_id_in_a_mychart_upload_keep_both(self):
        """Whichever system's record was here first, and whichever has the newer visit."""
        def record(day, org, allergy, med):
            return V.visit(day, V.meds(V.med(med, "20250110", i="1")), V.allergies(V.allergy(allergy, "20200101", i="2")), org=org)
        a, b = record("20260314", "A Health", "Penicillin", "Warfarin"), record("20260614", "B Health", "Latex", "Metformin")
        later = record("20260914", "A Health", "Penicillin", "Warfarin")
        export = folder_files(os.path.join(FIX, "epic-mychart", "willowbrook-export"))
        whole = lambda *docs: {**export, **{f"visit-records/v{n}.xml": x for n, x in enumerate(docs)}}   # noqa: E731
        for name, steps in (("A's alone, then both", (whole(a), whole(a, b))), ("both, then A's newer one", (whole(a, b), whole(a, b, later)))):
            with self.subTest(name):
                pid = self.profile(name)
                for files in steps:
                    self.save(pid, self.previewed(pid, files)[0])
                    d, both = assembled(pid), b in files.values()
                    self.assertEqual({p["name"] for p in d["problems"]}, {"Allergy: Penicillin"} | ({"Allergy: Latex"} if both else set()))
                    self.assertEqual(sorted(m["name"] for m in summary._medications(d, "2026-12-20")), ["Metformin", "Warfarin"] if both else ["Warfarin"])

    def test_another_servers_record_with_the_same_id_is_added_as_its_own(self):   # #967
        """A FHIR resource's key is its plain id, fhir:<type>/<id>, unless one upload mixes servers: clinic B's export
        after hospital A's, with the same ids, was taken for hospital A's records, left out as duplicates (#955 stops it
        replacing them). Now a record whose plain key a record of another server holds here (each says its server: its
        VER, the importer's) is added as its own, its key naming its server (fhir:<server>|<type>/<id>, as an upload
        mixing servers keys it); clinic B's file again is all duplicates, its newer one updates clinic B's records and
        never hospital A's, and hospital A's again finds its own."""
        status = lambda code: {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": code}]}   # noqa: E731
        pat = {"resourceType": "Patient", "id": "1", "name": [{"family": "Example", "given": ["Pat"]}], "birthDate": "1980-02-02"}
        med = lambda text, st="active", at="2026-03-01T10:00:00Z": {   # noqa: E731
            "resourceType": "MedicationRequest", "id": "1", "status": st, "intent": "order", "subject": {"reference": "Patient/1"},
            "medicationCodeableConcept": {"text": text}, "authoredOn": "2026-03-01", "dosageInstruction": [{"text": "1 tablet daily"}],
            "meta": {"lastUpdated": at}}
        cond = lambda text, st="active": {"resourceType": "Condition", "id": "1", "subject": {"reference": "Patient/1"}, "code": {"text": text},   # noqa: E731
                                          "clinicalStatus": status(st), "onsetDateTime": "2026-02-20"}

        def bundle(name, base, *rs):
            return {name: json.dumps({"resourceType": "Bundle", "type": "collection",
                                      "entry": [{"fullUrl": f"{base}/{r['resourceType']}/{r['id']}", "resource": r} for r in rs]})}

        def said(pid):
            d = assembled(pid)
            return (sorted((m["name"], m["spans"][-1]["status"]) for m in d.get("medications") or []),
                    sorted((p["name"], p["status"]) for p in d.get("problems") or []))
        a, b = "https://hospital-a.example/fhir", "https://clinic-b.example/fhir"
        hospital = bundle("hospital-a.json", a, pat, med("Metformin 500 mg tablet"), cond("Type 2 diabetes"))
        clinic = bundle("clinic-b.json", b, pat, med("Lisinopril 10 mg tablet", "stopped"), cond("Hypertension", "resolved"))
        pid = self.profile("Two portals, the same ids, both kept")
        self.assertEqual(self.save(pid, self.previewed(pid, hospital)[0])["state"], "done")
        j, _ = self.previewed(pid, clinic)
        self.assertEqual((j["counts"]["events"], j["duplicates"]["events"], j["duplicates"]["other"], j["duplicates"]["changed"]["n"]), (1, 0, 0, 0),
                         "clinic B's medication and problem are new")
        self.assertEqual(self.save(pid, j)["state"], "done")
        self.assertEqual(said(pid), ([("Lisinopril 10 mg tablet", "Stopped"), ("Metformin 500 mg tablet", "Active")],
                                     [("Hypertension", "Resolved"), ("Type 2 diabetes", "Active")]), "both portals'")
        db = dbm.connect()
        try:
            keys = sorted(e["key"] for e in records.assemble(db, pid, raw=True)["events"] if e.get("k") == "med")
        finally:
            db.close()
        self.assertEqual(keys, sorted([f"fhir:{b}|MedicationRequest/1", "fhir:MedicationRequest/1"]), "clinic B's key names its server")
        for files in (clinic, hospital):   # each portal's file again: its own records, nothing new
            j, _ = self.previewed(pid, files)
            self.assertFalse(j["new"], j["counts"])
            self.assertEqual((j["duplicates"]["events"], j["duplicates"]["other"]), (1, 1))
        # clinic B's newer file: its own medication updated, hospital A's as it was
        j, _ = self.previewed(pid, bundle("clinic-b-2.json", b, pat, med("Lisinopril 10 mg tablet", "active", "2026-09-01T10:00:00Z"),
                                          cond("Hypertension", "resolved")))
        self.assertEqual({k: j["duplicates"]["changed"][k] for k in ("n", "kinds")}, {"n": 1, "kinds": {"med": 1}})
        self.save(pid, j)
        self.assertEqual(said(pid)[0], [("Lisinopril 10 mg tablet", "Active"), ("Metformin 500 mg tablet", "Active")])
        self.assertEqual(rowless(assembled(pid)), [])

    def test_another_clinics_record_with_the_same_id_is_its_own(self):   # #968
        """#955 takes a record's source to be its key's importer prefix for every importer but FHIR (and a claim's
        insurer), so two C-CDA documents from two clinics whose ids collide (one root and extension) were one record: the
        second clinic's medication was put in the first's place, or left out as already here; and two CareSpace exports
        with a document of the same file name, the second clinic's left out. Now each says its source where the file says
        it (a C-CDA's custodian, a CareSpace export's clinic: its record's VER "source"), so the other clinic's is added
        as its own, its key naming it, and a record is updated only from its own clinic."""
        def ccd(custodian, med, status="active"):
            return {f"{custodian.split()[0].lower()}.xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <typeId root="2.16.840.1.113883.1.3" extension="POCD_HD000040"/><templateId root="2.16.840.1.113883.10.20.22.1.2"/>
  <id root="2.16.840.1.113883.19.5" extension="doc-1"/><code code="34133-9" codeSystem="2.16.840.1.113883.6.1"/>
  <effectiveTime value="20260310"/>
  <recordTarget><patientRole><id extension="1" root="2.16.840.1.113883.19.5.2"/><patient><name><given>Pat</given><family>Example</family></name></patient></patientRole></recordTarget>
  <custodian><assignedCustodian><representedCustodianOrganization><name>{custodian}</name></representedCustodianOrganization></assignedCustodian></custodian>
  <component><structuredBody><component><section><code code="10160-0" codeSystem="2.16.840.1.113883.6.1"/><title>Medications</title>
    <entry><substanceAdministration classCode="SBADM" moodCode="EVN"><id root="2.16.840.1.113883.19.5.9" extension="med-1"/>
      <statusCode code="{status}"/><effectiveTime><low value="20260301"/></effectiveTime>
      <consumable><manufacturedProduct><manufacturedMaterial><code code="1" codeSystem="2.16.840.1.113883.6.88" displayName="{med}"/></manufacturedMaterial></manufacturedProduct></consumable>
    </substanceAdministration></entry>
  </section></component></structuredBody></component>
</ClinicalDocument>"""}

        def meds(pid):
            return sorted((m["name"], m["spans"][-1]["status"]) for m in assembled(pid).get("medications") or [])
        pid = self.profile("Two clinics' C-CDAs, the same ids")
        self.assertEqual(self.save(pid, self.previewed(pid, ccd("Harbor Clinic (fictional)", "Metformin 500 mg tablet"))[0])["state"], "done")
        lakeside = ccd("Lakeside Clinic (fictional)", "Lisinopril 10 mg tablet", "completed")
        j, _ = self.previewed(pid, lakeside)
        self.assertEqual((j["counts"]["events"], j["duplicates"]["events"], j["duplicates"]["changed"]["n"]), (1, 0, 0), "Lakeside's is new")
        self.save(pid, j)
        self.assertEqual(meds(pid), [("Lisinopril 10 mg tablet", "Completed"), ("Metformin 500 mg tablet", "Active")])
        j, _ = self.previewed(pid, lakeside)
        self.assertFalse(j["new"], "Lakeside's file again: its own, here")
        j, _ = self.previewed(pid, ccd("Lakeside Clinic (fictional)", "Lisinopril 10 mg tablet", "active"))
        self.assertEqual({k: j["duplicates"]["changed"][k] for k in ("n", "kinds")}, {"n": 1, "kinds": {"med": 1}})
        self.save(pid, j)
        self.assertEqual(meds(pid), [("Lisinopril 10 mg tablet", "Active"), ("Metformin 500 mg tablet", "Active")], "Harbor's as it was")

    def test_another_clinics_carespace_document_of_the_same_name_is_its_own(self):   # #968
        """Two CareSpace exports from two clinics, each with a document of the same file name (its key, carespace:
        document/<name>): the second clinic's were left out as already here. Each says its clinic now (its CCD's
        custodian), so they're added as its own, and found again by their key naming it."""
        full = folder_files(os.path.join(FIX, "carespace", "full"))
        other = {**full, "carespace_ccd_full.xml": full["carespace_ccd_full.xml"].replace(b"Lakeshore Oncology Associates", b"Pinecrest Oncology (fictional)")}
        self.assertNotEqual(other, full)
        pid = self.profile("Two clinics' CareSpace exports")
        self.assertEqual(self.save(pid, self.previewed(pid, full)[0])["state"], "done")
        j, _ = self.previewed(pid, other)
        self.assertEqual(j["counts"].get("documents"), 2, "Pinecrest's documents are its own")
        self.save(pid, j)
        docs = [e for e in assembled(pid)["events"] if e["k"] == "document"]
        self.assertEqual(sorted(e["sub"].split(" · ")[-1] for e in docs), ["Lakeshore Oncology Associates"] * 2 + ["Pinecrest Oncology (fictional)"] * 2)
        j, _ = self.previewed(pid, other)
        self.assertEqual(j["counts"].get("documents"), 0, "Pinecrest's again: here")

    def test_an_observation_is_found_by_its_id_whichever_bundle_it_comes_in(self):   # #879
        """A FHIR Observation is the same record by its id whichever bundle it comes in: inside a DiagnosticReport (its
        labitem keyed by the report), or on its own (keyed by its day). Uploaded alone after coming in a report, it was
        taken for another source's: kept as a copy, with a lab day of its own beside the report's, or, its range
        corrected, as a second result. Now the same again is a duplicate, nothing added; its range corrected updates it
        in place, its row with it, and Undo puts it back; the other way round alike. Another source's of that time, its
        own Observation, stays another result (#885)."""
        t = "2025-09-10T08:30:00"

        def obs(oid, rng, v=5.2):
            return {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                    "code": {"coding": [{"system": "http://loinc.org", "code": "2823-3"}], "text": "Potassium"}, "effectiveDateTime": t,
                    "valueQuantity": {"value": v, "unit": "mmol/L"},
                    "referenceRange": [{"low": {"value": rng[0]}, "high": {"value": rng[1]}, "text": f"{rng[0]}-{rng[1]}"}]}
        na = {**obs("na-1", (135, 145), 140), "code": {"coding": [{"system": "http://loinc.org", "code": "2951-2"}], "text": "Sodium"}}

        def sent(*rs, report=False):
            rs = list(rs) + ([{"resourceType": "DiagnosticReport", "id": "bmp-1", "status": "final", "code": {"text": "Basic metabolic panel"},
                               "effectiveDateTime": t, "result": [{"reference": f"Observation/{r['id']}"} for r in rs]}] if report else [])
            return {"labs.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in rs]})}

        def said(pid):   # each Potassium result: its range and flag, and its row's range as printed
            got = assembled(pid)
            self.assertEqual(rowless(got), [], "every result with its row")
            drawer = crossmatch._rows(got)
            return sorted((p[2], p[3], p[4], got["details"][str(at[0])]["rows"][at[1]][3]) for s in got["labs"] if s["name"] == "Potassium, Blood"
                          for p in s["pts"] for at in [crossmatch._row_of(drawer, s, p)])
        for first, again in ((True, False), (False, True)):   # in its report, then alone; alone, then in its report
            with self.subTest(report_first=first):
                pid = self.profile(f"An Observation, {'its report' if first else 'alone'} first")
                self.assertEqual(self.save(pid, self.previewed(pid, sent(obs("k-1", (3.5, 5.3)), na, report=first))[0])["state"], "done")
                before, n = said(pid), count(pid)
                self.assertEqual(before, [(3.5, 5.3, "", "3.5-5.3")])
                j, _ = self.previewed(pid, sent(obs("k-1", (3.5, 5.3)), report=again))   # the same Observation
                self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"]["copies"], j["duplicates"]["updates"]), (False, 1, 0, 0), j["duplicates"])
                self.assertEqual(self.save(pid, j)["state"], "discarded")
                self.assertEqual(count(pid), n, "nothing added")
                j, _ = self.previewed(pid, sent(obs("k-1", (3.5, 5.1)), report=again))   # its range corrected
                self.assertEqual((j["duplicates"]["results"], j["duplicates"]["copies"], j["duplicates"]["updates"], j["counts"]["results"]),
                                 (0, 0, 1, 0), j["duplicates"])
                done = self.save(pid, j)
                self.assertEqual((done["state"], done["counts"].get("updated")), ("done", 1), done)
                self.assertEqual(said(pid), [(3.5, 5.1, "H", "3.5-5.1")], "updated in place, its row with it")
                self.assertEqual({k: v for k, v in count(pid).items() if k != "imports"}, {k: v for k, v in n.items() if k != "imports"})
                r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(said(pid), before, "undone: as it was")
                j, _ = self.previewed(pid, sent(obs("plan-k", (3.5, 5.1)), report=again))   # another source's at that time
                self.assertEqual((j["duplicates"]["copies"], j["duplicates"]["updates"]), (1, 0), j["duplicates"])
                self.assertEqual(self.save(pid, j)["state"], "done")
                self.assertEqual(said(pid), [(3.5, 5.1, "H", "3.5-5.1"), (3.5, 5.3, "", "3.5-5.3")], "another result, its own row")

    def test_another_source_at_one_time_is_never_the_same_record(self):   # #885
        """Only the same record of the same source is updated in place (#869): an Observation by its own id, a report
        by its own. A hospital's FHIR file of Potassium 5.05 (3.5–5.0, High) and Sodium, results on their own (no
        report), then a health plan's of that Potassium at that time, another Observation in a labitem keyed by the same
        day: with no range it's a duplicate, with another range (3.5–5.1) a copy with its own row, and the hospital's
        result and row keep their range and flag. Both were taken for the hospital's sent again ("1 lab result already
        here from the same source is updated"): the plan's no range and no flag, or its range, replaced the hospital's.
        The hospital's Observation sent again, its range corrected, is updated in place, the plan's copy as it was."""
        t = "2025-09-03T08:30:00"

        def obs(oid, code, name, v, unit, rng=None, flag=None):
            r = {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                 "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
                 "valueQuantity": {"value": v, "unit": unit}}
            if rng:
                r["referenceRange"] = [{"low": {"value": rng[0]}, "high": {"value": rng[1]}, "text": f"{rng[0]}-{rng[1]}"}]
            if flag:
                r["interpretation"] = [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": flag}]}]
            return r
        sent = lambda name, *rs: {name: json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in rs]})}   # noqa: E731
        k = lambda oid, rng=None, flag=None: obs(oid, "2823-3", "Potassium", 5.05, "mmol/L", rng, flag)   # noqa: E731

        def said(pid):   # each result: its range and flag, and its row's range as printed and flag as read
            got = assembled(pid)
            drawer, out = crossmatch._rows(got), {}
            for s in got["labs"]:
                for p in s["pts"]:
                    at = crossmatch._row_of(drawer, s, p)
                    row = at and got["details"][str(at[0])]["rows"][at[1]]
                    out.setdefault(s["name"], []).append((p[2], p[3], p[4], row and row[3], row and ranges.read_flag(row[4], p[1], p[2], p[3], p[5])))
            self.assertEqual(rowless(got), [], "every result with its own row")
            return {n: sorted(v) for n, v in out.items()}

        pid = self.profile("Two sources at one time")
        hospital = sent("hospital.json", k("hosp-k", (3.5, 5.0), "H"), obs("hosp-na", "2951-2", "Sodium", 140, "mmol/L", (135, 145)))
        self.assertEqual(self.save(pid, self.previewed(pid, hospital)[0])["state"], "done")
        before = said(pid)
        self.assertEqual(before, {"Potassium, Blood": [(3.5, 5.0, "H", "3.5-5.0", "H")], "Sodium, Blood": [(135, 145, "", "135-145", "")]})
        j, _ = self.previewed(pid, sent("plan.json", k("plan-77")))   # the plan's, no range: a duplicate
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("copies", 0), j["duplicates"].get("updates", 0)), (False, 1, 0, 0), j["duplicates"])
        self.assertEqual(self.save(pid, j)["state"], "discarded")
        self.assertEqual(said(pid), before, "the hospital's result and row as they were")
        j, _ = self.previewed(pid, sent("plan.json", k("plan-77", (3.5, 5.1))))   # its own range: a copy, with its own row
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"].get("copies", 0), j["duplicates"].get("brings"), j["duplicates"].get("updates", 0)),
                         (True, 0, 1, {"range": 1}, 0), j["duplicates"])
        done = self.save(pid, j)
        self.assertEqual((done["state"], done["counts"]["results"], done["counts"].get("updated")), ("done", 1, None), done)
        self.assertEqual(said(pid), {**before, "Potassium, Blood": [(3.5, 5.0, "H", "3.5-5.0", "H"), (3.5, 5.1, "", "3.5-5.1", "")]},
                         "two results, each its own range and row")
        j, _ = self.previewed(pid, sent("hospital.json", k("hosp-k", (3.5, 5.2))))   # the hospital's own, amended
        self.assertEqual((j["duplicates"]["results"], j["duplicates"].get("copies", 0), j["duplicates"].get("updates", 0)), (0, 0, 1), j["duplicates"])
        self.assertEqual(self.save(pid, j)["counts"].get("updated"), 1)
        self.assertEqual(said(pid), {**before, "Potassium, Blood": [(3.5, 5.1, "", "3.5-5.1", ""), (3.5, 5.2, "", "3.5-5.2", "")]},
                         "the hospital's updated in place, the plan's copy as it was")

    def test_another_servers_result_with_the_same_ids_is_never_updated_in_place(self):   # #970
        """The rows rule (#869, #885) took a result for the same record by its own id alone (a FHIR Observation's, a
        report's, a C-CDA organizer's), never asking whose: hospital A's FHIR export (Potassium 5.05, 3.5–5.0, High, in
        report bmp-1), then clinic B's with the same ids and its own range (3.5–5.2, no flag) was taken for A's sent
        again, and A's result and row were updated in its place, its High gone; two clinics' C-CDAs with the same
        organizer id the same. Now a lab event says its source (its server, a C-CDA's custodian: its "ver"), and a
        result is updated in place only from its own: B's is a copy with its own row, A's as it was; A's file again,
        amended, updates A's alone."""
        t = "2025-09-03T08:30:00"

        def fhir_file(base, hi, flag=None):
            obs = {"resourceType": "Observation", "id": "k-1", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                   "code": {"coding": [{"system": "http://loinc.org", "code": "2823-3"}], "text": "Potassium"}, "effectiveDateTime": t,
                   "valueQuantity": {"value": 5.05, "unit": "mmol/L"},
                   "referenceRange": [{"low": {"value": 3.5}, "high": {"value": hi}, "text": f"3.5-{hi}"}]}
            if flag:
                obs["interpretation"] = [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": flag}]}]
            rep = {"resourceType": "DiagnosticReport", "id": "bmp-1", "status": "final", "code": {"text": "Basic metabolic panel"},
                   "effectiveDateTime": t, "result": [{"reference": "Observation/k-1"}]}
            return {f"{base.split('//')[1].split('.')[0]}.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
                {"fullUrl": f"{base}/{r['resourceType']}/{r['id']}", "resource": r} for r in (obs, rep)]})}

        def ccda_file(custodian, hi, flag=None):
            return {f"{custodian.split()[0].lower()}.xml": f"""<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <typeId root="2.16.840.1.113883.1.3" extension="POCD_HD000040"/><templateId root="2.16.840.1.113883.10.20.22.1.2"/>
  <id root="2.16.840.1.113883.19.5" extension="doc-1"/><code code="34133-9" codeSystem="2.16.840.1.113883.6.1"/>
  <effectiveTime value="20250903"/>
  <recordTarget><patientRole><id extension="1" root="2.16.840.1.113883.19.5.2"/><patient><name><given>Pat</given><family>Example</family></name></patient></patientRole></recordTarget>
  <custodian><assignedCustodian><representedCustodianOrganization><name>{custodian}</name></representedCustodianOrganization></assignedCustodian></custodian>
  <component><structuredBody><component><section><code code="30954-2" codeSystem="2.16.840.1.113883.6.1"/><title>Results</title>
    <entry><organizer classCode="BATTERY" moodCode="EVN"><id root="2.16.840.1.113883.19.5.7" extension="org-1"/>
      <code code="24321-2" codeSystem="2.16.840.1.113883.6.1" displayName="Basic metabolic panel"/><statusCode code="completed"/>
      <effectiveTime value="20250903083000"/>
      <component><observation classCode="OBS" moodCode="EVN"><id root="2.16.840.1.113883.19.5.8" extension="obs-1"/>
        <code code="2823-3" codeSystem="2.16.840.1.113883.6.1" displayName="Potassium"/><statusCode code="completed"/>
        <effectiveTime value="20250903083000"/><value xsi:type="PQ" value="5.05" unit="mmol/L"/>
        {f'<interpretationCode code="{flag}" codeSystem="2.16.840.1.113883.5.83"/>' if flag else ''}
        <referenceRange><observationRange><value xsi:type="IVL_PQ"><low value="3.5" unit="mmol/L"/><high value="{hi}" unit="mmol/L"/></value></observationRange></referenceRange>
      </observation></component>
    </organizer></entry>
  </section></component></structuredBody></component>
</ClinicalDocument>"""}

        def said(pid):   # each Potassium result: its range and flag, and its row's range as printed and flag as read
            got = assembled(pid)
            drawer = crossmatch._rows(got)
            self.assertEqual(rowless(got), [], "every result with its own row")
            return sorted((p[2], p[3], p[4], row[3], ranges.read_flag(row[4], p[1], p[2], p[3], p[5])) for s in got["labs"]
                          for p in s["pts"] for at in [crossmatch._row_of(drawer, s, p)] for row in [got["details"][str(at[0])]["rows"][at[1]]])
        cases = {"fhir": (lambda hi, flag=None: fhir_file("https://hospital-a.example/fhir", hi, flag),
                          lambda hi, flag=None: fhir_file("https://clinic-b.example/fhir", hi, flag), "3.5-5.0", "3.5-5.2", "3.5-5.1"),
                 "ccda": (lambda hi, flag=None: ccda_file("Harbor Clinic (fictional)", hi, flag),
                          lambda hi, flag=None: ccda_file("Lakeside Clinic (fictional)", hi, flag), "3.5 - 5.0", "3.5 - 5.2", "3.5 - 5.1")}
        for name, (a, b, ra, rb, ra2) in cases.items():
            with self.subTest(name):
                pid = self.profile(f"Two sources' results with the same ids, {name}")
                self.assertEqual(self.save(pid, self.previewed(pid, a(5.0, "H"))[0])["state"], "done")
                self.assertEqual(said(pid), [(3.5, 5.0, "H", ra, "H")])
                j, _ = self.previewed(pid, b(5.2))   # the other source's, the same ids, its own range: a copy, its own row
                self.assertEqual((j["duplicates"].get("updates", 0), j["duplicates"].get("copies", 0), j["duplicates"].get("brings")),
                                 (0, 1, {"range": 1}), j["duplicates"])
                self.assertEqual(self.save(pid, j)["counts"].get("updated"), None)
                self.assertEqual(said(pid), [(3.5, 5.0, "H", ra, "H"), (3.5, 5.2, "", rb, "")], "each source's, its own range and row")
                j, _ = self.previewed(pid, a(5.1))   # the first source's own, amended: it alone updated
                self.assertEqual((j["duplicates"].get("updates", 0), j["duplicates"].get("copies", 0)), (1, 0), j["duplicates"])
                self.assertEqual(self.save(pid, j)["counts"].get("updated"), 1)
                self.assertEqual(said(pid), [(3.5, 5.1, "", ra2, ""), (3.5, 5.2, "", rb, "")], "the first's updated, the other's as it was")

    def test_a_value_its_source_amends_is_updated_in_place(self):   # #877
        """A FHIR Observation sent again with its value amended (the hospital's Potassium 5.05, then 5.25, the same id)
        was added beside the old one, a second result with a second row, the old (wrong) value shown beside the
        corrected one. Now the same record from the same source is updated in place whatever changes, its value too,
        result and row, the old value kept for Undo; another source's result at that time with another value (a health
        plan's 5.4, another Observation) is its own result, never taken for the hospital's amended."""
        t = "2025-09-03T08:30:00"
        k = lambda oid, v, rng=(3.5, 5.0): {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],   # noqa: E731
                                            "code": {"coding": [{"system": "http://loinc.org", "code": "2823-3"}], "text": "Potassium"}, "effectiveDateTime": t,
                                            "valueQuantity": {"value": v, "unit": "mmol/L"}, "referenceRange": [{"low": {"value": rng[0]}, "high": {"value": rng[1]}}]}
        sent = lambda name, *rs: {name: json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in rs]})}   # noqa: E731

        def said(pid):   # each Potassium result: its value, and its row's value as printed
            got = assembled(pid)
            drawer, out = crossmatch._rows(got), []
            for s in got["labs"]:
                for p in s["pts"]:
                    at = crossmatch._row_of(drawer, s, p)
                    out.append((p[1], p[4], at and got["details"][str(at[0])]["rows"][at[1]][1]))
            self.assertEqual(crossmatch.lab_faults(got), [], "each result with its row, in one lab day")
            return sorted(out)

        pid = self.profile("A value amended")
        self.assertEqual(self.save(pid, self.previewed(pid, sent("hospital.json", k("hosp-k", 5.05)))[0])["state"], "done")
        before, n = said(pid), count(pid)
        self.assertEqual(before, [(5.05, "H", "5.05")])
        j, _ = self.previewed(pid, sent("hospital.json", k("hosp-k", 5.25)))
        self.assertEqual((j["new"], j["counts"]["results"], j["duplicates"].get("updates", 0)), (True, 0, 1), j["duplicates"])
        done = self.save(pid, j)
        self.assertEqual((done["state"], done["counts"]["results"], done["counts"].get("updated")), ("done", 0, 1), done)
        self.assertEqual((said(pid), {x: v for x, v in count(pid).items() if x != "imports"}), ([(5.25, "H", "5.25")], {x: v for x, v in n.items() if x != "imports"}),
                         "one result, its value and its row's as sent now, nothing added")
        report = {"resourceType": "DiagnosticReport", "id": "plan-bmp", "status": "final", "category": [{"coding": [{"code": "LAB"}]}],
                  "code": {"text": "Basic metabolic panel"}, "effectiveDateTime": t, "result": [{"reference": "Observation/plan-78"}]}
        j, _ = self.previewed(pid, sent("plan.json", report, k("plan-78", 5.4, (3.5, 5.1))))   # another source's report, at that time
        self.assertEqual((j["counts"]["results"], j["duplicates"].get("updates", 0)), (1, 0), j["duplicates"])
        plan = self.save(pid, j)
        self.assertEqual(said(pid), [(5.25, "H", "5.25"), (5.4, "H", "5.4")], "its own result, the hospital's as it was")
        for iid in (plan["import_id"], done["import_id"]):
            r = self.robin.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(said(pid), before, "undone: 5.05 again, its row with it")

    def test_an_older_file_never_puts_back_a_corrected_result(self):
        """June's export says a result corrected since March; March's, added after it, leaves it as it is, whether each
        result says when it was last changed or the file says when it was made. The
        review says so, with a box to use the older file's all the same. In date order it's updated, the value here and
        the new one named. Where nothing tells which is newer, the review says that, with its box."""
        t = "2026-03-04T09:00:00-05:00"

        def sent(v, at=None, made=None, also=None):
            rs = [{"resourceType": "Observation", "id": "k", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                   "code": {"coding": [{"system": "http://loinc.org", "code": "2823-3"}], "text": "Potassium"}, "effectiveDateTime": t,
                   "valueQuantity": {"value": v, "unit": "mmol/L"}, **({"meta": {"lastUpdated": at}} if at else {})}]
            if also:
                rs.append({**rs[0], "id": "na-" + also, "code": {"coding": [{"system": "http://loinc.org", "code": "2951-2"}], "text": "Sodium"},
                           "effectiveDateTime": also, "valueQuantity": {"value": 140, "unit": "mmol/L"}, "meta": {}})
            return {f"{v}.json": json.dumps({"resourceType": "Bundle", "type": "collection", **({"timestamp": made} if made else {}),
                                             "entry": [{"fullUrl": f"https://portal.example/fhir/Observation/{r['id']}", "resource": r} for r in rs]})}

        def here(pid):
            got = assembled(pid)
            self.assertEqual(rowless(got), [])
            drawer = crossmatch._rows(got)
            return [(p[1], got["details"][str(at[0])]["rows"][at[1]][1]) for s in got["labs"] if s["loinc"] == "2823-3" for p in s["pts"]
                    for at in [crossmatch._row_of(drawer, s, p)]]
        ways = {"each result's own date": (sent(4.1, at="2026-03-05T10:00:00Z"), sent(6.2, at="2026-06-02T10:00:00Z")),
                "the file's date": (sent(4.1, made="2026-03-10T08:00:00Z"), sent(6.2, made="2026-06-20T08:00:00Z"))}
        for how, (march, june) in ways.items():
            with self.subTest(how):
                pid = self.profile(f"Older after newer, {how}")
                self.save(pid, self.previewed(pid, june)[0])
                j, _ = self.previewed(pid, march)
                d = j["duplicates"]
                self.assertEqual((j["new"], d["updates"], d["updated"]), (False, 0, []), d)
                self.assertEqual([(x["title"], x["what"]) for x in d["older"]], [("Potassium, Blood", [["value", "6.2", "4.1"]])], d)
                r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={}, headers=H)
                self.assertEqual((r.status_code, here(pid)), (202, [(6.2, "6.2")]), r.text)
                j, _ = self.previewed(pid, march)
                self.save(pid, j, keep=[j["duplicates"]["older"][0]["ref"]])
                self.assertEqual(here(pid), [(4.1, "4.1")], "ticked: the older file's after all")
                pid = self.profile(f"In order, {how}")
                self.save(pid, self.previewed(pid, march)[0])
                j, _ = self.previewed(pid, june)
                self.assertEqual([(x["title"], x["what"], x.get("unsure")) for x in j["duplicates"]["updated"]], [("Potassium, Blood", [["value", "4.1", "6.2"]], None)])
                newer = self.save(pid, j)
                self.assertEqual((here(pid), self.previewed(pid, march)[0]["duplicates"]["updates"]), ([(6.2, "6.2")], 0), "and March's after both, too")
                r = self.robin.post(f"/api/profiles/{pid}/imports/{newer['import_id']}/undo", headers=H)
                self.assertEqual((r.status_code, here(pid)), (200, [(4.1, "4.1")]), r.text)
                self.assertEqual(self.previewed(pid, june)[0]["duplicates"]["updates"], 1, "undone, June's is the newer again")
        # one says when each result was changed, the other only when the file was made: those two are compared
        both = lambda v, month: sent(v, at=f"2026-{month}-05T10:00:00Z", made=f"2026-{month}-06T08:00:00Z")   # noqa: E731
        for june, march in ((sent(6.2, made="2026-06-06T08:00:00Z"), both(4.1, "03")), (both(6.2, "06"), sent(4.1, made="2026-03-06T08:00:00Z")),
                            (sent(6.2, at="2026-06-05T10:00:00Z"), sent(4.1, made="2026-03-06T08:00:00Z"))):
            pid = self.profile("One of each")
            self.save(pid, self.previewed(pid, june)[0])
            d = self.previewed(pid, march)[0]["duplicates"]
            self.assertEqual((d["updates"], len(d["older"])), (0, 1), d)
            pid = self.profile("One of each, in order")
            self.save(pid, self.previewed(pid, march)[0])
            j, _ = self.previewed(pid, june)
            self.assertEqual([x.get("unsure") for x in j["duplicates"]["updated"]], [None])
            self.save(pid, j)
            self.assertEqual(self.previewed(pid, march)[0]["duplicates"]["updates"], 0)
        pid = self.profile("The files' own dates say otherwise")
        self.save(pid, self.previewed(pid, sent(6.2, at="2026-03-01T10:00:00Z", made="2026-06-06T08:00:00Z"))[0])
        self.assertTrue(self.previewed(pid, sent(4.1, made="2026-03-06T08:00:00Z"))[0]["duplicates"]["updated"][0].get("unsure"))
        pid = self.profile("Nothing says which is newer")
        self.save(pid, self.previewed(pid, sent(6.2))[0])
        j, _ = self.previewed(pid, sent(4.1))
        x, = j["duplicates"]["updated"]
        self.assertEqual((x["what"], x["unsure"], j["duplicates"]["older"]), ([["value", "6.2", "4.1"]], True, []))
        self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", json={"keep": [x["ref"]]}, headers=H)
        self.assertEqual(here(pid), [(6.2, "6.2")], "ticked: left as it is")
        # the latest date in a file says what it covers, not when it was made: a correction in one visit's file, after
        # an export to June, isn't the older
        pid = self.profile("One visit's file, corrected")
        self.save(pid, self.previewed(pid, sent(4.1, also="2026-06-01"))[0])
        j, _ = self.previewed(pid, sent(6.2))
        x, = j["duplicates"]["updated"]
        self.assertEqual((x["what"], x.get("unsure"), j["duplicates"]["older"]), ([["value", "4.1", "6.2"]], True, []))
        self.save(pid, j)
        self.assertEqual(here(pid), [(6.2, "6.2")])
        x, = self.previewed(pid, sent(4.4, made="2026-03-10T08:00:00Z"))[0]["duplicates"]["updated"]
        self.assertTrue(x.get("unsure"), "nor is what's here now, its file saying no date")

    def test_a_date_fixed_by_hand_stays_when_the_source_corrects_the_value(self):
        """A result moved to another day by hand keeps that day when its source corrects its value, and when that import
        is undone; undoing the fix afterwards works too."""
        pid = self.profile("Date fixed, value corrected")
        self.save(pid, self.previewed(pid, portal(lab("k", 4.1, "2026-03-05T20:00:00Z")))[0])
        s = assembled(pid)["labs"][0]
        r = self.robin.post(f"/api/profiles/{pid}/edits/result-day", headers=H, json={
            "day": "2026-03-06", "imp": s["imp"], "test": s["name"], "unit": s["unit"], "t": s["pts"][0][0], "value": s["pts"][0][5]})
        self.assertEqual(r.status_code, 201, r.text)
        eid = r.json()["id"]
        now = lambda: [(p[0][:10], p[1]) for s in assembled(pid)["labs"] for p in s["pts"]]   # noqa: E731
        fixes = lambda: [e["found"] for e in assembled(pid)["edits"]]   # noqa: E731
        self.assertEqual((now(), fixes()), ([("2026-03-06", 4.1)], [True]))
        done = self.save(pid, self.previewed(pid, portal(lab("k", 4.9, "2026-04-05T12:00:00Z")))[0])
        self.assertEqual((done["counts"].get("updated"), now(), fixes()), (1, [("2026-03-06", 4.9)], [True]))
        r = self.robin.post(f"/api/profiles/{pid}/imports/{done['import_id']}/undo", headers=H)
        self.assertEqual((r.status_code, now(), fixes()), (200, [("2026-03-06", 4.1)], [True]), r.text)
        self.assertEqual(self.robin.delete(f"/api/profiles/{pid}/edits/{eid}", headers=H).status_code, 200)
        self.assertEqual(now(), [("2026-03-05", 4.1)])

    def test_a_record_here_its_source_withdrew_is_named(self):
        """A later file marks a result and a problem already here as entered in error: the review names both, shown open,
        and leaves them; not where what's here is a newer version, nor another portal's record with the same id."""
        cond = lambda what="Asthma", **more: {"resourceType": "Condition", "id": "c", "code": {"text": what}, "onsetDateTime": "2026-01-02", **more}   # noqa: E731
        pid = self.profile("Withdrawn since")
        sodium = lab("na", 140, name="Sodium", code="2951-2")
        self.save(pid, self.previewed(pid, portal(lab("k", 7.9, "2026-03-05T20:00:00Z"), sodium, cond()))[0])
        error = {"verificationStatus": {"coding": [{"code": "entered-in-error"}]}}
        later = lambda at: portal(lab("k", 7.9, at, status="entered-in-error"), sodium, cond(**error))   # noqa: E731
        j, _ = self.previewed(pid, later("2026-04-05T12:00:00Z"))
        said = ("2 records already here are marked as cancelled, withdrawn or entered in error in this upload: Asthma (2026-01-02); "
                "Potassium 7.9 mmol/L (2026-03-05). Adding it leaves them here as they are.")
        self.assertIn(said, j["warnings"])
        self.assertIn(said, j["check"])
        self.assertFalse(j["new"])
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H).status_code, 200)
        db = dbm.connect()   # cancelled, it names nothing any more
        try:
            left = [crypto.dec(x) for r in db.execute("SELECT summary, warnings FROM jobs WHERE id=?", (j["id"],)) for x in r if x]
        finally:
            db.close()
        self.assertNotIn("Asthma", json.dumps(left))
        j, _ = self.previewed(pid, later("2026-03-01T12:00:00Z"))
        self.assertEqual([w[:21] for w in j["warnings"] if "already here" in w], ["1 record already here"], "the newer result isn't")
        j, _ = self.previewed(pid, {"b.json": later("2026-04-05T12:00:00Z")["portal.json"].replace("portal.example", "other.example")})
        self.assertFalse([w for w in j["warnings"] if "already here" in w])
        bare = lambda *rs: {"b.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in rs]})}   # noqa: E731
        j, _ = self.previewed(pid, bare(lab("k", 9, "2026-04-05T12:00:00Z", name="Chloride", code="2075-0", status="entered-in-error"),
                                        cond("Gout", **error), sodium))
        self.assertFalse([w for w in j["warnings"] if "already here" in w], "another place's records with the same ids")
        self.assertTrue([w for w in self.previewed(pid, bare(cond(**error), sodium))[0]["warnings"] if "already here" in w])
        j, _ = self.previewed(pid, portal(lab("k", 7.9, "2026-04-05T12:00:00Z", name="Potassium, serum", status="entered-in-error"), sodium))
        self.assertTrue([w for w in j["warnings"] if "Potassium 7.9" in w], "the same server's record by its id, whatever its words")
        kin = lambda **more: {"resourceType": "FamilyMemberHistory", "id": "f", "status": "completed", "relationship": {"text": "mother"},   # noqa: E731
                              "condition": [{"code": {"text": "Asthma"}}], **more}
        self.save(pid, self.previewed(pid, portal(kin()))[0])
        j, _ = self.previewed(pid, portal(kin(status="entered-in-error"), sodium))
        self.assertTrue([w for w in j["warnings"] if "in this upload: Family history: Mother. Adding" in w], j["warnings"])

    def test_the_review_says_whose_records_they_are_and_keeps_nothing_of_it(self):
        """The name and birth date a file gives are in its review, beside the profile's where they aren't the same; once
        it's saved or cancelled neither is in the job, its warnings, the import or the activity log. It stops nothing."""
        pid = self.profile("Bob")
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                settings.put(db, "person.birthDate", "1950-01-01", pid=pid)
        finally:
            db.close()
        with open(os.path.join(FIX, "fhir", "bundle", "patient-everything.json"), encoding="utf-8") as f:
            sent = {"everything.json": f.read()}
        for end in ("cancel", "save"):
            j, _ = self.previewed(pid, sent)
            self.assertEqual(j["people"], {"text": ["This upload says its records are of Robin Example, born Apr 2, 1980.",
                                                    "This profile's birth date is another: Jan 1, 1950.", "This profile has another name: Bob (fictional)."],
                                           "differs": True})
            self.assertNotIn("Robin Example", json.dumps(j["warnings"]))
            if end == "save":
                self.assertEqual(self.save(pid, j)["state"], "done")
            else:
                self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H).status_code, 200)
            self.assertIsNone(self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json().get("people"))
            db = dbm.connect()
            try:
                left = [crypto.dec(x) for r in db.execute("SELECT summary, warnings FROM jobs WHERE id=?", (j["id"],)) for x in r if x]
                left += [json.dumps(records._dec(r[0])) for r in db.execute("SELECT meta FROM imports WHERE profile_id=?", (pid,))]
                left += [str(tuple(r)) for r in db.execute("SELECT * FROM activity WHERE profile_id=?", (pid,))]
            finally:
                db.close()
            self.assertFalse([x for x in left if "Robin Example" in x or "1980-04-02" in x or "Apr 2, 1980" in x])
            self.assertFalse(os.path.exists(jobs.preview_path(pid, j["id"])))

    def test_a_copy_only_with_its_own_row(self):   # #868
        """One rule for a result already here, an upload's and Type them in's alike (preview.find): kept as a copy only
        with its own row, its lab day with it, and said by what it brings. Potassium 5.3 typed with no range, then again
        with 3.5–5.1: the second's labitem (keyed by its test, time and value, so by key a duplicate) was left out while
        its result was kept, so the check said "won't be saved again", the save "nothing new" with no Undo, and every lab
        day of that date counted it. Now its row says it's added again with its range, the save counts it with an
        import to undo, and each typed import's lab day holds its own result; the same again is a duplicate."""
        pid, c = self.profile("Typed again with its range"), self.robin
        row = {"date": "2025-07-01", "time": "08:00", "test": "Potassium", "value": "5.3", "unit": "mmol/L"}
        typed = lambda r, save=False: c.post(f"/api/profiles/{pid}/manual", json={"rows": [r], "save": save}, headers=H)
        first = typed(row, True)
        self.assertEqual(first.status_code, 200, first.text)
        ranged = {**row, "range": "3.5-5.1"}
        j = typed(ranged).json()
        self.assertEqual([(x["duplicate"], x["copy"]) for x in j["rows"]], [(False, "range")], "already here, kept with its range")
        self.assertEqual(j["duplicates"], 0)
        r = typed(ranged, True)
        self.assertEqual(r.status_code, 200, r.text)
        saved = r.json()
        self.assertEqual((saved["counts"]["typed"], saved["skipped"], saved["import_id"] is not None, saved["counts"]["results"]),
                         ({"labs": 1}, 0, True, 1), "counted as saved, with an import to undo")
        j = typed(ranged).json()
        self.assertEqual([(x["duplicate"], x["copy"]) for x in j["rows"]], [(True, None)], "the same again: a duplicate")
        got = assembled(pid)
        days = [e for e in got["events"] if e["k"] == "lab"]
        self.assertEqual(sorted(len(got["details"][str(e["id"])]["ids"]) for e in days), [1, 1], "each typed import's lab day, its own row")
        self.assertEqual(rowless(got), [], "no result without its row in its own import's lab day")
        pts = [p for s in got["labs"] if s["name"] == "Potassium, Blood" for p in s["pts"]]
        self.assertEqual([(p[2], p[3], p[4]) for p in pts], [(3.5, 5.1, "H")] * 2, "read as one result, High (#825)")
        r = c.post(f"/api/profiles/{pid}/imports/{saved['import_id']}/undo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        got = assembled(pid)
        self.assertEqual([(p[2], p[3], p[4]) for s in got["labs"] for p in s["pts"]], [(None, None, "")], "undone: as typed first")
        # an upload's alike: a C-CDA-like FHIR file with its range and a flag, then a spreadsheet of the same, one with a
        # flag of its own ("A"), one with nothing more: each copy said by what it brings, each with its lab day's row
        pid = self.profile("Uploaded again")
        obs = lambda oid, code, name, v, unit, rng: {"resource": {"resourceType": "Observation", "id": oid, "status": "final",
            "category": [{"coding": [{"code": "laboratory"}]}], "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name},
            "effectiveDateTime": "2025-07-02T08:30:00", "valueQuantity": {"value": v, "unit": unit}, **({"referenceRange": [rng]} if rng else {})}}
        bundle = {"resourceType": "Bundle", "type": "collection", "entry": [obs("na", "2951-2", "Sodium", 150, "mmol/L", {"low": {"value": 135}, "high": {"value": 145}}),
                                                                             obs("alt", "1742-6", "ALT", 60, "U/L", None)]}
        self.assertEqual(self.save(pid, self.previewed(pid, {"labs.json": json.dumps(bundle)})[0])["state"], "done")
        sheet = ("Date,Time,Test,Value,Unit,Reference range,Flag\n2025-07-02,08:30,Sodium,150,mmol/L,,\n"
                 "2025-07-02,08:30,ALT,60,U/L,,A\n")
        j, _ = self.previewed(pid, {"labs.csv": sheet})
        self.assertEqual((j["duplicates"]["copies"], j["duplicates"]["brings"], j["duplicates"]["results"]), (2, {"flag": 1, "row": 1}, 0), j["duplicates"])
        self.assertEqual(self.save(pid, j)["state"], "done")
        self.assertEqual(rowless(assembled(pid)), [], "each copy with its row")

    def test_no_result_without_its_row(self):   # #878
        """No lab result is saved without its row, a text result neither, whatever the upload: after every save the
        records keep to what every lab day keeps to (rowless: crossmatch.lab_faults). A result new to the profile whose
        labitem the profile has by key was saved with no row and no lab day, the Timeline's badge counting it while no
        drawer listed it: a FHIR file's results on their own, then a health plan's of that day with a Glucose and a urine
        colour new (one key names a day's results); a report sent again with two Observations added; the portal's export
        after a hospital's file of that day (its LDL and urine colour on their own); a CareSpace panel, an Epic order and a
        C-CDA organizer sent again with a result added. Each is kept with its own row, in a lab day holding it, the rest
        duplicates as before. A spreadsheet and Type them in, keyed by result, alike. And each importer's fixtures,
        uploaded into a profile of their own and again."""
        t = "2025-12-02T08:30:00"

        def obs(oid, code, name, v, unit=""):
            return {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                    "code": {"coding": [{"system": "http://loinc.org", "code": code}], "text": name}, "effectiveDateTime": t,
                    **({"valueQuantity": {"value": v, "unit": unit}} if isinstance(v, (int, float)) else {"valueString": v})}

        def fhir(*loose, report=None):   # report: (its id, [its Observations])
            rs = list(loose) + (report[1] if report else [])
            if report:
                rs.append({"resourceType": "DiagnosticReport", "id": report[0], "status": "final", "code": {"text": "Basic panel"},
                           "effectiveDateTime": t, "result": [{"reference": f"Observation/{o['id']}"} for o in report[1]]})
            return {"labs.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in rs]})}
        k, g = lambda oid: obs(oid, "2823-3", "Potassium", 4.1, "mmol/L"), lambda oid: obs(oid, "2345-7", "Glucose", 95, "mg/dL")   # noqa: E731
        colour = lambda oid: obs(oid, "5778-6", "Color of Urine", "Yellow")   # noqa: E731

        def epic(*parts):   # one order at one time, each part (test, unit, value) a component of its result
            details = {"r0": {"orderName": "Basic panel", "results": [{"name": "Basic panel", "orderMetadata": {"prioritizedInstantISO": t, "resultType": "LAB"},
                       "resultComponents": [{"componentInfo": {"name": n, "units": u}, "componentResultInfo": {"value": str(v), "numericValue": v if isinstance(v, (int, float)) else None,
                                                                                                              "referenceRange": {"formattedReferenceRange": ""}}} for n, u, v in parts]}]}}
            return {"test-results/fictional_test_results_raw.json": json.dumps({"groups": [{"resultList": ["r0"]}], "details": details})}

        def carespace(*rows):
            with tempfile.TemporaryDirectory() as into:
                out = {}
                for rel, path in M.carespace([(n, u, t, v, "") for n, u, v in rows], into).items():
                    with open(path, "rb") as f:
                        out[rel] = f.read()
                return out
        ccda = lambda *rows: {"labs.xml": M.ccda([(n, u, t, str(v), "") for n, u, v in rows]).replace(   # noqa: E731
            '<organizer classCode="BATTERY" moodCode="EVN">', '<organizer classCode="BATTERY" moodCode="EVN"><id root="2.16.840.1.113883.19.5.99" extension="panel-1"/>')}
        sheet = lambda *rows: {"labs.csv": "Date,Time,Test,Value,Unit\n" + "".join(f"2025-12-02,08:30,{n},{v},{u}\n" for n, u, v in rows)}   # noqa: E731
        K, G, C = ("Potassium", "mmol/L", 4.1), ("Glucose", "mg/dL", 95), ("Color of Urine", "", "Yellow")
        cases = {   # kind: (the first file, the second, the results the second adds: (series, value))
            "FHIR, another source's of the day": (fhir(k("hosp-k")), fhir(k("plan-k"), g("plan-g"), colour("plan-c")), {("Glucose, Blood", 95), ("Color of Urine", "Yellow")}),
            "FHIR, a report sent again": (fhir(report=("rep-1", [k("k1")])), fhir(report=("rep-1", [k("k1"), g("g1"), colour("c1")])),
                                          {("Glucose, Blood", 95), ("Color of Urine", "Yellow")}),
            "FHIR, a portal's export after a hospital's file": (fhir(k("h-k"), obs("h-na", "2951-2", "Sodium", 140, "mmol/L")),
                                                                 fhir(obs("p-ldl", "13457-7", "LDL Cholesterol", 162, "mg/dL"), colour("p-c"),
                                                                      report=("p-cbc", [obs("p-hgb", "718-7", "Hemoglobin", 12.1, "g/dL")])),
                                                                 {("LDL Cholesterol", 162), ("Color of Urine", "Yellow"), ("Hemoglobin", 12.1)}),
            "CareSpace, a panel sent again": (carespace(K), carespace(K, G), {("Glucose, Blood", 95)}),
            "Epic, an order sent again": (epic(K), epic(K, G, C), {("Glucose, Blood", 95), ("Color of Urine", "Yellow")}),
            "C-CDA, an organizer sent again": (ccda(K), ccda(K, G, C), {("Glucose, Blood", 95), ("Color of Urine", "Yellow")}),
            "a spreadsheet": (sheet(K), sheet(K, G, C), {("Glucose, Blood", 95), ("Color of Urine", "Yellow")}),
        }
        got = lambda d: {(s["name"], x[1]) for s in d["labs"] for x in s["pts"] + (s.get("txt") or [])}   # noqa: E731
        for kind, (first, second, adds) in cases.items():
            with self.subTest(kind):
                pid = self.profile(kind)
                self.assertEqual(self.save(pid, self.previewed(pid, first)[0])["state"], "done")
                self.assertEqual(rowless(assembled(pid)), [], "the first")
                before = got(assembled(pid))
                j, _ = self.previewed(pid, second)
                self.assertEqual(self.save(pid, j)["state"], "done", j)
                after = assembled(pid)
                self.assertEqual(rowless(after), [], "the second: each new result with its row")
                self.assertEqual({(n, float(v) if isinstance(v, (int, float)) else v) for n, v in got(after) - before},
                                 {(n, float(v) if isinstance(v, (int, float)) else v) for n, v in adds}, "what it adds, no more")
        pid, c = self.profile("Typed in"), self.robin   # Type them in: a row keyed by its result, as a spreadsheet's
        typed = lambda rows: c.post(f"/api/profiles/{pid}/manual", json={"rows": [{"date": t[:10], "time": t[11:16], "test": n, "value": str(v), "unit": u}   # noqa: E731
                                                                                  for n, u, v in rows], "save": True}, headers=H)
        self.assertEqual(typed([K]).status_code, 200)
        self.assertEqual(typed([K, G, C]).status_code, 200)
        self.assertEqual(rowless(assembled(pid)), [], "typed in")
        for name in sorted(os.listdir(FIX)):   # every importer's fixtures, uploaded and again
            for case in sorted(os.listdir(os.path.join(FIX, name))):
                root = os.path.join(FIX, name, case)
                if not os.path.isdir(root) or case.startswith(("_", ".")):
                    continue
                with self.subTest(f"{name}/{case}"):
                    pid, files = self.profile(f"{name}/{case}"), folder_files(root)
                    j = self.chosen(pid, self.previewed(pid, files)[0])
                    self.assertEqual(self.save(pid, j)["state"], "done", j)
                    self.assertEqual(rowless(assembled(pid)), [], "uploaded")
                    self.save(pid, self.chosen(pid, self.previewed(pid, files)[0]))
                    self.assertEqual(rowless(assembled(pid)), [], "uploaded again")

    def test_a_vitals_copy_keeps_what_it_brings(self):   # #880
        """A vital sign already here whose copy from another source brings a range or a flag is kept as a copy (#846),
        with no row: a visit's Vitals have none, no lab day lists them (#868's rule is for lab results). A hospital's
        heart rate of 112 with no range, then a portal's of it with 60–100 and High: the copy was left out as a
        duplicate, so Body and activity and Labs said 112 with no range and no flag. Now it's kept, the reading is read
        as one with the range and flag (crossmatch.copies), and the same again is a duplicate."""
        t = "2025-08-20T10:15:00"

        def vital(oid, rng=None, flag=None):
            r = {"resourceType": "Observation", "id": oid, "status": "final", "category": [{"coding": [{"code": "vital-signs"}]}],
                 "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}], "text": "Heart rate"}, "effectiveDateTime": t,
                 "valueQuantity": {"value": 112, "unit": "/min"}}
            if rng:
                r["referenceRange"] = [{"low": {"value": rng[0]}, "high": {"value": rng[1]}, "text": f"{rng[0]}-{rng[1]}"}]
            if flag:
                r["interpretation"] = [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": flag}]}]
            return {"vitals.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r}]})}
        pid = self.profile("A vital's copy")
        self.assertEqual(self.save(pid, self.previewed(pid, vital("hosp-hr"))[0])["state"], "done")
        portal = vital("portal-hr", (60, 100), "H")
        j, _ = self.previewed(pid, portal)
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"]["copies"], j["duplicates"]["brings"]), (True, 0, 1, {"range": 1}), j["duplicates"])
        self.assertEqual(self.save(pid, j)["state"], "done")
        got = assembled(pid)
        pts = [p for s in got["labs"] if s.get("panel") == "Vitals" for p in s["pts"]]
        self.assertEqual([(p[1], p[2], p[3], p[4]) for p in pts], [(112, 60, 100, "H")] * 2, "the reading with its range and flag, either copy")
        self.assertEqual(rowless(got), [])
        j, _ = self.previewed(pid, portal)   # the same again
        self.assertEqual((j["new"], j["duplicates"]["results"], j["duplicates"]["copies"]), (False, 1, 0), j["duplicates"])

    def test_a_file_read_again_after_its_reading_changed(self):   # #874
        """A file imported before #870 changed how it reads (a FHIR Quantity's bound, "<=5" or ">60", kept as text; a
        C-CDA document's "4,5", "=<5" or "1.2E-3" too), uploaded again: its review says each result is already here
        and its save adds nothing. preview.find matched points only with points and text only with text, so each was
        added again beside its older copy (Labs charted the one and listed the other as text)."""
        from server.importers import ccda, fhir
        t = lambda d: f"2025-08-0{d}T08:00:00"   # noqa: E731
        rows = [("eGFR", "mL/min/1.73m2", t(1), ">60", ">=60"), ("C-Reactive Protein", "mg/L", t(2), "=<5", "<5"),
                ("Potassium", "mmol/L", t(3), "4,5", "3.5-5.1"), ("Troponin I", "ng/mL", t(4), "0,500", "<0.04"),
                ("AST", "U/L", t(5), "≥60", "10-40"), ("Bilirubin, Total", "mg/dL", t(6), "1.2E-3", "0.1-1.2")]
        for fmt, name, text, parse in (("fhir", "labs.json", M.fhir(rows), fhir.parse), ("ccda", "labs.xml", M.ccda(rows), ccda.parse)):
            with self.subTest(fmt=fmt):
                pid, path = self.profile(f"Read again, {fmt}"), self.write_tmp(text)
                data = parse({name: path})["data"]
                db = dbm.connect()
                try:
                    with dbm.transaction(db):   # as an import before #870 kept it: each a text result
                        records.store(db, pid, M.read_before(data), "upload", fmt=fmt)
                finally:
                    db.close()
                n, pts = count(pid), sum(len(s["pts"]) for s in data["labs"])
                self.assertEqual((n["results"], pts), (0, len(rows)), "kept as text, read as points now")
                j, _ = self.previewed(pid, {name: text})
                self.assertEqual((j["new"], j["counts"]["results"], j["duplicates"]["results"], j["duplicates"]["copies"], j["duplicates"]["updates"]),
                                 (False, 0, pts, 0, 0), j["duplicates"])
                self.assertEqual(self.save(pid, j)["state"], "discarded", "nothing to add")
                self.assertEqual(count(pid), n, "nothing added")

    def test_a_file_read_again_once_critical_is_kept(self):
        """A file imported before its results' "critical" was kept ("HH" as "H", "AA" as "A"), uploaded again: each is
        already here, none asked about as changed, and its save adds nothing."""
        t = "2025-08-01T08:00:00"
        row = lambda i, v, code: {"resourceType": "Observation", "id": f"crit{i}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],   # noqa: E731
                                  "code": {"text": f"Zorblatt {i} (fictional)"}, "effectiveDateTime": t, "valueQuantity": {"value": v, "unit": "U/L"},
                                  "referenceRange": [{"low": {"value": 10}, "high": {"value": 20}}], "interpretation": [{"coding": [{"code": code}]}]}
        flags = [(1, 30, "HH"), (2, 5, "LL"), (3, 15, "AA"), (4, 30, "AA")]
        path = lambda *p: os.path.join(ROOT, "tests", "fixtures", "importers", *p)   # noqa: E731
        with open(path("ccda", "riverbend-visit", "riverbend-visit.xml"), "rb") as f:
            riverbend = f.read()
        cares = {}
        for d, _, names in os.walk(path("carespace", "full")):
            for n in names:
                with open(os.path.join(d, n), "rb") as f:
                    cares[os.path.relpath(os.path.join(d, n), path("carespace")).replace(os.sep, "/")] = f.read()
        plain = lambda f: {"HH": "H", "LL": "L", "AA": "A"}.get(f, f)   # noqa: E731
        for fmt, files, want in (("fhir", portal(*(row(*x) for x in flags)), {"HH", "LL", "AA"}), ("ccda", {"visit.xml": riverbend}, {"LL"}),
                                 ("carespace", cares, {"HH"}),
                                 ("csv", {"labs.csv": "Date,Test,Value,Unit,Range,Flag\n" + "".join(
                                     f"2025-08-01,Zorblatt {i},{v},U/L,10-20,{w}\n" for (i, v, _), w in zip(flags, ("Critical", "AA", "Panic", "HH")))}, {"HH", "LL", "AA"})):
            with self.subTest(fmt=fmt):
                pid, src = self.profile(f"Critical again, {fmt}"), tempfile.mkdtemp(dir=TMP)
                for n, body in files.items():
                    os.makedirs(os.path.dirname(os.path.join(src, n)), exist_ok=True)
                    with open(os.path.join(src, n), "wb") as f:
                        f.write(body if isinstance(body, bytes) else body.encode())
                data = reg.get(fmt).parse(reg.files_in(src))["data"]
                self.assertEqual({p[4] for s in data["labs"] for p in s["pts"]} & {"HH", "LL", "AA"}, want)
                old = copy.deepcopy(data)
                for s in old["labs"]:
                    s["pts"] = [[*p[:4], plain(p[4]), *p[5:]] for p in s["pts"]]
                for d in old["details"].values():
                    if isinstance(d, dict) and d.get("type") == "result":
                        d["rows"] = [[*r[:4], plain(r[4])] for r in d["rows"]]
                db = dbm.connect()
                try:
                    with dbm.transaction(db):
                        records.store(db, pid, old, "upload", fmt=fmt)
                finally:
                    db.close()
                n = count(pid)
                j, _ = self.previewed(pid, files)
                self.assertEqual((j["new"], j["counts"]["results"], j["duplicates"]["copies"], j["duplicates"]["updates"], j["duplicates"]["updated"],
                                  j["duplicates"]["older"]), (False, 0, 0, 0, [], []), j["duplicates"])
                self.assertEqual(self.save(pid, j)["state"], "discarded", "nothing to add")
                self.assertEqual(count(pid), n, "nothing added")

    def write_tmp(self, text):
        path = os.path.join(TMP, f"tmp-{time.time_ns()}.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    # ---------------------------------------------------------------- cancelling, roles, encryption

    def test_cancel_leaves_nothing(self):
        pid = self.profile("Cancel")
        j, up = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH})
        path = jobs.preview_path(pid, j["id"])
        self.assertTrue(os.path.isfile(path))
        r = self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.robin.get(f"/api/profiles/{pid}/jobs/{j['id']}").json()["state"], "discarded")
        self.assertFalse(os.path.exists(path))
        self.assertEqual(count(pid), {"imports": 0, "events": 0, "series": 0, "results": 0, "documents": 0})
        db = dbm.connect()
        try:
            self.assertEqual(uploads.info(db, pid, up)["state"], "discarded")
            self.assertFalse(os.path.exists(uploads.folder(pid, up)))
            self.assertEqual(len(activity.for_profile(db, pid, action="discard")), 1)
        finally:
            db.close()
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/confirm", headers=H).status_code, 409)
        self.assertEqual(self.robin.post(f"/api/profiles/{pid}/jobs/{j['id']}/discard", headers=H).status_code, 409)

    def test_roles(self):
        j, _ = self.previewed(self.pid, {"labs.csv": CSV_HEAD + APRIL})
        for action in ("confirm", "discard"):
            url = f"/api/profiles/{self.pid}/jobs/{j['id']}/{action}"
            self.assertEqual(self.kim.post(url, headers=H).status_code, 403)    # a viewer can't
            self.assertEqual(self.lee.post(url, headers=H).status_code, 404)    # a stranger isn't told it exists
            self.assertEqual(self.robin.post(url).status_code, 403)             # the CSRF header
            self.assertEqual(client().post(url, headers=H).status_code, 401)
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/jobs/{j['id']}").json()["state"], "preview")
        self.assertEqual(self.robin.post(f"/api/profiles/{self.pid}/jobs/99999/confirm", headers=H).status_code, 404)
        done = self.save(self.pid, j, c=self.ash)   # an editor can
        self.assertEqual(done["state"], "done")
        db = dbm.connect()
        try:
            a = [x for x in activity.for_profile(db, self.pid, action="import") if x["detail"].get("job") == j["id"]]
            self.assertEqual(a[0]["actor"], "ash")
        finally:
            db.close()

    def test_preview_is_encrypted_on_disk(self):
        pid = self.profile("Sealed")
        j, _ = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH})
        with open(jobs.preview_path(pid, j["id"]), "rb") as f:
            raw = f.read()
        self.assertTrue(crypto.encrypted(raw))
        self.assertNotIn(b"Hemoglobin", raw)
        self.assertIn("Hemoglobin", crypto.read_file(jobs.preview_path(pid, j["id"])).decode())
        db = dbm.connect()
        try:
            summary = db.execute("SELECT summary FROM jobs WHERE id=?", (j["id"],)).fetchone()[0]
            self.assertTrue(summary.startswith(crypto.FIELD))
        finally:
            db.close()

    def test_key_hashes_are_backfilled_and_never_plain(self):
        pid = self.profile("Backfill")
        self.save(pid, self.previewed(pid, folder_files(os.path.join(FIX, CASES["ccda"])))[0])
        db = dbm.connect()
        try:
            rows = lambda t: dict(db.execute(f"SELECT id, key_hash FROM {t} WHERE profile_id=?", (pid,)).fetchall())
            before = {t: rows(t) for t in ("events", "series")}
            self.assertTrue(all(len(h) == 32 for h in before["events"].values()), before)
            keys = [json.loads(crypto.dec(r[0]))["key"] for r in db.execute("SELECT body FROM events WHERE profile_id=?", (pid,))]
            self.assertFalse(set(keys) & set(before["events"].values()))   # a hash, not the key
            for t in ("events", "series"):
                db.execute(f"UPDATE {t} SET key_hash=NULL WHERE profile_id=?", (pid,))
            n = records.backfill_key_hashes(db)
            self.assertGreaterEqual(n, len(before["events"]) + len(before["series"]))
            self.assertEqual({t: rows(t) for t in ("events", "series")}, before)
            self.assertEqual(records.backfill_key_hashes(db), 0)   # done once
            dump = "\n".join(str(tuple(r)) for t in ("events", "series", "jobs") for r in db.execute(f"SELECT * FROM {t}"))
            self.assertNotIn(keys[0], dump)
        finally:
            db.close()

    def test_same_upload_while_previewed_returns_the_job(self):
        pid = self.profile("Again")
        j, up = self.previewed(pid, {"labs.csv": CSV_HEAD + MARCH})
        r = self.robin.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H)
        self.assertEqual(r.json()["id"], j["id"])


class Keys(unittest.TestCase):
    """#89: every importer's output has unique, stable keys, whatever order the files come in."""

    def test_unique_and_stable(self):
        seen = 0
        for name in sorted(os.listdir(FIX)):
            for case in sorted(os.listdir(os.path.join(FIX, name))):
                root = os.path.join(FIX, name, case)
                if not os.path.isdir(root) or case.startswith(("_", ".")):   # __pycache__ beside a fixture script
                    continue
                with self.subTest(f"{name}/{case}"):
                    files = reg.files_in(root)
                    a = reg.run(files)["data"]
                    b = reg.run(dict(reversed(list(files.items()))))["data"]
                    for part in ("events", "labs"):
                        ka = [x.get("key") for x in a[part]]
                        kb = [x.get("key") for x in b[part]]
                        self.assertEqual(sorted(map(str, ka)), sorted(map(str, kb)))
                        present = [k for k in ka if k]
                        self.assertEqual(len(present), len(set(present)))
                        if name != "sanguity":   # it passes the original importer's keys through, or none
                            self.assertNotIn(None, ka, f"{part} without a key")
                            if part == "events":   # an Apple Health export's Health Records keep the FHIR importer's
                                # keys, so the same records uploaded on their own are duplicates (#165)
                                ok = (name + ":", "fhir:") if name == "apple-health" else name + ":"
                                self.assertTrue(all(k.startswith(ok) for k in ka), ka)
                    seen += 1
        self.assertGreater(seen, 5)


if __name__ == "__main__":
    try:
        ok = unittest.main(exit=False, verbosity=2).result.wasSuccessful()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(not ok)
