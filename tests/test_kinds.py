#!/usr/bin/env python3
"""The kinds of value the records' fields hold (server/kinds.py): asked of a file being added (importers.check), and kept to
as stored rows are read (records.py, watch_store.py), for every field of the table (tests/odd_records.py) and every kind of
value: the profile's pages, its summary and card as PDFs, a share link, its export and Undo. Fictional data only.

  python3 tests/test_kinds.py
"""
import ast, glob, io, json, os, random, re, shutil, sys, tempfile, time, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-kinds-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, db as dbm, export, history, importers, kinds, main, profiles as prof, records, share_links, uploads, watch_store   # noqa: E402
from tests import odd_records as odd   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = "harbour lantern pebble crow"
FIX = os.path.join(ROOT, "tests", "fixtures")
# what each page of a profile asks for
READ = ("data", "watch", "documents", "edits", "look", "news", "imports", "summary", "emergency", "insurance", "insurance/suggestions",
        "costs/tax-report?year=2026", "calendar", "medications/supply", "medications/doses", "journal", "prep", "requests", "appeals", "visit-workouts",
        "latest/seen", "doc-tags", "labmaps", "settings", "settings/sections")


class Kinds(unittest.TestCase):
    KINDS = (5, 3.7, True, "x", ["x"], {"a": 1}, [["a", "b"]], [["a"]], [[["a"], ["b"]]], [{"a": [1]}], None)

    @classmethod
    def setUpClass(cls):
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        cls.db = dbm.connect()
        cls.uid = accounts.create(cls.db, "ines", password=PW)[0]
        cls.ines = TestClient(main.app, base_url="http://testserver")
        r = cls.ines.post("/api/login", json={"username": "ines", "password": PW}, headers=H)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, ignore_errors=True)

    # ---------------------------------------------------------------- helpers

    def profile(self):
        return prof.create_profile(self.db, "Ines (fictional)", owner_id=self.uid, watch_file=None)

    def upload(self, pid, files):
        up = uploads.create(self.db, pid, self.uid)
        for rel, data in files.items():
            uploads.add_file(self.db, pid, up, rel, io.BytesIO(data))
        uploads.finish(self.db, pid, up)
        return up

    def stored(self, data, pid=None):
        """(profile, import) of data saved as it is, not asked importers.check, as a row stored before may be."""
        pid = pid or self.profile()
        data = {**data, "labs": [{**s, "pts": []} if not isinstance(s.get("pts"), (list, type(None))) else s for s in data["labs"]]}
        with dbm.transaction(self.db):   # (a series' results are rows of their own)
            iid = records.store(self.db, pid, {k: v for k, v in data.items() if k != "watch"}, "upload", fmt="sanguity")
        if data.get("watch"):
            watch_store.save_import(self.db, pid, odd.whole()["watch"], iid)
            watch_store._write(watch_store._target(self.db, pid)[0], json.loads(json.dumps(data["watch"])))
        return pid, iid

    def saved_as_it_is(self, data, fixes):
        """(profile, import) of data saved without asking importers.check, as an older version may have, its corrections too."""
        pid = self.profile()
        with dbm.transaction(self.db):
            iid = records.store(self.db, pid, data, "upload", fmt="sanguity")
            export.restore(self.db, pid, fixes, lambda rel: None, [])
        return pid, iid

    def what_fails(self, pid, iid, again=True):
        """What can't be done of a profile's records: its page, every record's details, its export (put together, written, and
        taken again) and the undo of its import."""
        def taken_again():
            p = export.plan(self.db, pid)
            b"".join(export.stream(p, "ines"))
            if again:
                self.assertEqual(importers.check({"data": json.loads(json.dumps(p["data"])), "warnings": []}, None, True), [])

        def undone():
            history.undo(self.db, pid, iid, {"id": self.uid, "username": "ines"})
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events WHERE profile_id=? AND import_id=?", (pid, iid)).fetchone()[0], 0)
        ids, bad = [r[0] for r in self.db.execute("SELECT id FROM events WHERE profile_id=?", (pid,))], []
        for what, do in (("page", lambda: records.page(self.db, pid)), ("details", lambda: records.details(self.db, pid, ids)),
                         ("export", taken_again), ("undo", undone)):
            try:
                do()
            except Exception as e:   # weakened: whatever it raises is what's counted, and the test fails on it
                bad.append(f"{what}: {type(e).__name__}: {e}")
        return bad

    # ---------------------------------------------------------------- the table, field by field

    def test_a_file_is_asked_for_every_field(self):
        """Each place of the table with a value of each other kind: said in a sentence naming what holds it, never what it held;
        whole records, and a field of no value or left out, are fine."""
        data = odd.whole()
        self.assertEqual(importers.check({"data": data, "warnings": []}, None, True), [])
        by_v = {}
        for v in ("SECRET", 5, True, ["SECRET"], {"SECRET": 1}, [{"SECRET": 1}], None):
            said = 0
            for path in odd.places(data):
                with self.subTest(path=path, v=v):
                    got = kinds.wrong(odd.put(data, path, v)) if len(path) > 1 or not isinstance(v, (str, bool, int)) else []
                    self.assertNotIn("SECRET", " ".join(got))
                    self.assertTrue(all(" must be " in x for x in got), got)
                    said += bool(got)
            by_v[str(v)] = said
        n = len(odd.places(data))
        self.assertTrue(all(x > n * .8 for k, x in by_v.items() if k not in ("SECRET", "None")), (n, by_v))
        self.assertLess(by_v["None"], n * .05)   # (only a point's or a day's own time and number)

    def test_every_field_as_its_read_holds_its_kind(self):
        """What the pages are sent of rows stored with a value of another kind in one place each says nothing wrong when asked as
        a file is; every record is there, and every request a page makes is answered."""
        whole = odd.whole()
        for name, v in odd.ODD.items():
            with self.subTest(v=name):
                data, n = odd.spread(v)
                self.assertGreater(n, 2000)
                pid, iid = self.stored(data)
                for path in READ:
                    r = self.ines.get(f"/api/profiles/{pid}/{path}")
                    self.assertIn(r.status_code, (200, 204), (path, r.text[:200]))
                got = json.loads(records.served(self.db, pid))
                for part in ("events", "costs", "problems", "upcoming"):
                    self.assertGreaterEqual(len(got[part]), len(data[part]) - len(whole[part]), part)
                self.assertEqual(self.wrong_kinds(got), [])
                sections = [x["id"] for x in self.ines.get(f"/api/profiles/{pid}/summary").json()["sections"]]
                for path, body in (("summary/pdf", {"sections": sections}), ("emergency/pdf", {}), ("summary/lab-day", {"day": "2026-03-02"})):
                    r = self.ines.post(f"/api/profiles/{pid}/{path}", json=body, headers=H)
                    self.assertEqual((r.status_code, r.content[:5]), (200, b"%PDF-"), (path, r.text[:200]))
                r = self.ines.post(f"/api/profiles/{pid}/links", json={"sections": list(share_links.SECTION_IDS), "from": "2000-01-01"}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                r = self.ines.post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]}, headers=H)
                self.assertEqual(r.status_code, 200, r.text[:200])
                self.assertEqual(self.what_fails(pid, iid, again=name != "a text"), [])   # (a text is a key: one of them all)

    @staticmethod
    def names_in_the_code():
        """(the names the server's code gives what it notes in the records, starting with "_"; every other word in it that
        could be a field's name and isn't one of the table's)."""
        words = set()
        for path in glob.glob(os.path.join(ROOT, "server", "**", "*.py"), recursive=True):
            with open(path, encoding="utf-8") as f:
                words |= {n.value for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                          and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{1,30}", n.value)}
        table = {k for part in (kinds.EVENT, kinds.DETAIL, kinds.SERIES, kinds.COST, kinds.META, kinds.META.fields["problems"].of) for k in part.fields}
        words -= table | {"events", "details", "labs", "costs", "imports", "watch"}
        return sorted(w for w in words if w.startswith("_")), sorted(w for w in words if not w.startswith("_"))

    def test_the_apps_own_names_in_a_record_change_nothing(self):
        """Every name the server's code uses that the table hasn't, in events, details, series, costs, problems and at the top,
        with values of each shape, passed by the check and saved: every page is answered, a share link made before is too, and
        the records are exported and undone; what the app notes under its own names is its own."""
        own, rest = self.names_in_the_code()
        self.assertLessEqual({"_docLinks", "_docKeys", "_docMade", "_unlisted", "_fileRecords", "_hiddenKeys", "_keys"}, set(own))
        self.assertIn("keyDoc", rest)
        sound = {"events": [{"id": 1, "t": "2026-01-02", "k": "visit", "title": "Visit (fictional)", "key": "test:sound"}], "details": {}, "labs": [], "costs": []}
        for v in (5, "x", True, [1], ["x"], {"a": 1}, [{"a": 1}], [["a", "b"]]):
            with self.subTest(v=v):
                data = odd.whole()
                for names in (own, rest):
                    more = {k: v for k in names}
                    n = max(e["id"] for e in data["events"])
                    for e in [e for e in data["events"] if e["id"] <= len(odd.KINDS)]:
                        n += 1
                        data["events"].append({**e, **more, "id": n, "key": f"test:event/{n}"})
                        data["details"][str(n)] = {**data["details"][str(e["id"])], **more}
                    data["labs"].append({**data["labs"][0], **more, "key": f"test:lab/{n}", "name": f"Test {n}"})
                    data["costs"].append({**data["costs"][0], **more, "id": None})
                    data["problems"].append({**data["problems"][0], **more, "key": f"test:problem/{n}"})
                    data.update({k: x for k, x in more.items() if k not in importers.OPTIONAL_KEYS and k not in kinds.KEPT})
                self.assertEqual(importers.check({"data": data, "warnings": []}, None, True), [])
                pid, _ = self.stored(sound)
                r = self.ines.post(f"/api/profiles/{pid}/links", json={"sections": list(share_links.SECTION_IDS), "from": "2000-01-01"}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                token = r.json()["path"].split("#", 1)[1]
                _, iid = self.stored(data, pid)
                for path in READ:
                    r = self.ines.get(f"/api/profiles/{pid}/{path}")
                    self.assertIn(r.status_code, (200, 204), (path, r.text[:200]))
                r = self.ines.post("/api/share/view", json={"token": token}, headers=H)
                self.assertEqual(r.status_code, 200, r.text[:200])
                got = json.loads(records.served(self.db, pid))
                self.assertEqual([k for x in (got, *got["events"]) for k in own if k in x], [])
                self.assertEqual([e["id"] for e in got["events"] if e.get("keyDoc") == v], [])
                self.assertEqual(len(got["events"]), len(data["events"]) + 1)
                self.assertEqual(self.what_fails(pid, iid), [])

    @staticmethod
    def wrong_kinds(got):
        """kinds.wrong of what's served, but for what the app adds of its own."""
        ev = [{k: v for k, v in e.items() if k in kinds.EVENT.fields} for e in got["events"]]
        meta = {k: got[k] for k in ("problems", "upcoming", "milestones", "clinicWeights") if k in got}
        return kinds.wrong({"events": ev, "details": got["details"], "labs": got["labs"], "costs": got["costs"], **meta})

    def test_records_of_nothing_but_other_kinds(self):
        for name, v in odd.ODD.items():
            with self.subTest(v=name):
                pid, iid = self.stored(odd.odd(v))
                got = json.loads(records.served(self.db, pid))
                self.assertEqual(self.wrong_kinds(got), [])
                self.assertEqual(len(got["events"]), len(odd.whole()["events"]))
                for part, at in (("events", got["events"]), ("details", got["details"].values()), ("labs", got["labs"])):
                    self.assertEqual([k for x in at for k in odd.OWN[part] if k in x and x[k] == v], [], part)   # (the app's own)
                self.assertEqual(self.what_fails(pid, iid), [])

    def test_what_can_be_kept_is(self):
        """A number where text goes is kept as text, a number written as text as a number, a text where a list of them goes as
        one, a time that goes on after its date as the date; the rest of the record as it was."""
        data = odd.whole()
        data["problems"] = [{"name": "Allergy: Peanut", "type": "Allergy", "substance": "Peanut", "reactions": "Hives"}, {"name": 250}]
        data["familyHistory"] = [{"relation": "Mother", "conditions": "Asthma"}]
        data["upcoming"] = [{"t": "2027-01-05", "title": 7}]
        data["labs"][0]["pts"] = [["2026-03-01", "41"], ["2026-03-02 (approx.)", 42], ["2026-03-03", {"a": 1}], 7]
        data["events"][1].update(t=["2026", "x"], sub=5)
        data["details"]["2"]["rows"] = [["Ferritin", 41, ["ng/mL"], None, ""], 7, ["Iron", "5"]]
        pid, _ = self.stored(data)
        got = json.loads(records.served(self.db, pid))
        self.assertEqual([(p["name"], p.get("reactions")) for p in got["problems"]], [("Allergy: Peanut", ["Hives"]), ("250", None)])
        self.assertEqual([c["name"] for c in got["familyHistory"][0]["conditions"]], ["Asthma"])
        self.assertEqual(got["upcoming"][0]["title"], "7")
        self.assertEqual([p[:2] for p in next(s for s in got["labs"] if s["name"] == "Test 1")["pts"]], [["2026-03-01", 41.0], ["2026-03-02", 42]])
        e = next(e for e in got["events"] if e["title"] == "labitem title 2")
        self.assertEqual((e["t"], e["sub"]), ("2026 x", "5"))
        self.assertEqual([r[:3] for r in got["details"][str(e["id"])]["rows"]], [["Ferritin", "41", "ng/mL"], ["Iron", "5", ""]])

    def test_a_time_that_isnt_text_is_none(self):
        """An event's time that's a number, true or an object: the event is shown with none. One that's text stays as it is."""
        times = [5, 20260302, True, {"a": 1}, [7], "soon", "", "2026-03-02"]
        data = {"events": [{"id": n, "t": t, "k": "visit", "title": f"Visit {n}", "key": f"test:{n}"} for n, t in enumerate(times, start=1)],
                "details": {}, "labs": [], "costs": []}
        got = json.loads(records.served(self.db, self.stored(data)[0]))
        self.assertEqual({e["title"]: e["t"] for e in got["events"]},
                         {f"Visit {n}": t if isinstance(t, str) else "" for n, t in enumerate(times, start=1)})

    def test_a_count_of_abnormal_results_may_be_true(self):
        data = {"events": [{"id": 1, "t": "2026-03-02", "k": "visit", "title": "Visit", "abn": True}], "details": {}, "labs": [], "costs": []}
        self.assertEqual(importers.check({"data": data, "warnings": []}, None, True), [])
        (e,) = json.loads(records.served(self.db, self.stored(data)[0]))["events"]
        self.assertEqual((e["abn"], type(e["abn"])), (1, int))

    def test_a_phones_doses(self):
        """The watch data's doses: a sound one passes and is read as it is; of another kind they're refused, and read without."""
        data = {"events": [], "details": {}, "labs": [], "costs": []}
        sound = [["2026-03-02T08:00:00-06:00", "Metformin", "taken", 1.0, "tablet", "Apple Health"], ["2026-03-02T20:00:00-06:00", "Metformin", "skipped", None, "", "Apple Health"]]
        self.assertEqual(importers.check({"data": {**data, "watch": {"med_doses": sound}}, "warnings": []}, None, True), [])
        self.assertEqual(kinds.read("watch", {"med_doses": sound}), {"med_doses": sound})
        for v, said, read in ((5, "med_doses must be a list", None), ([sound[0], ["2026-03-02", "Metformin", ["taken"], 1, "", ""]], "med_doses 1: its status must be text", [sound[0]])):
            (got,) = importers.check({"data": {**data, "watch": {"med_doses": v}}, "warnings": []}, None, True)
            self.assertIn(said, got)
            self.assertEqual(kinds.read("watch", {"med_doses": v}).get("med_doses"), read)

    def test_an_export_says_what_it_left_out(self):
        """What can't be read isn't in the export, whose README.txt says how many; nothing is said where all of it can be."""
        def readme(pid):
            z = zipfile.ZipFile(io.BytesIO(b"".join(export.stream(export.plan(self.db, pid), "ines"))))
            return z.read(next(n for n in z.namelist() if n.endswith("README.txt"))).decode()
        whole = odd.whole()
        self.assertNotIn("couldn't be read", readme(self.stored(whole)[0]))
        one = odd.put(whole, ("details", "7", "note"), {"a": 1})
        pid, _ = self.stored(one)
        self.assertIn("\n1 value couldn't be read and isn't in this export.\n", readme(pid))
        pid, _ = self.stored(odd.put(one, ("labs", 0, "pts", 0, 0), ["x"]))
        self.assertIn("\n2 values couldn't be read and aren't in this export.\n", readme(pid))

    def test_an_exports_own_parts_say_what_they_need(self):
        """A journal's entry, an insurance plan and a records request of another kind are said in a sentence too."""
        data = {"events": [], "details": {}, "labs": [], "costs": []}
        for part, v, said in (("journal", ["x"], "journal 0 must be an object"), ("insurance", [{"kind": 5}], "insurance 0: its kind must be text"),
                              ("insurance", [{"relation": ["x"]}], "insurance 0: its relation must be text"),
                              ("requests", [{"rule": {"a": 1}}], "requests 0: its rule must be text")):
            self.assertEqual(importers.check({"data": {**data, part: v}, "warnings": []}, None, True), [said])

    # ---------------------------------------------------------------- a full export's fields, at any depth

    def full_export(self):
        """data.json of an export of records from three importers and typed in, with corrections of its lab results, lab
        days, visits and claims."""
        pid = self.profile()
        for case in (("fhir", "bundle"), ("carespace", "full"), ("csv", "us_comma"), ("bcbs", "member-export")):
            out = importers.run(importers.files_in(os.path.join(FIX, "importers", *case)))
            with dbm.transaction(self.db):
                records.store(self.db, pid, out["data"], "upload", fmt=out["importer"])
        by = {}
        for e in self.ines.get(f"/api/profiles/{pid}/data").json()["events"]:
            by.setdefault(e["k"], []).append(e)
        items, days = by["labitem"], by["lab"]
        for body in ({"event": items[0]["id"], "action": "merge", "other": items[1]["id"]},
                     {"event": items[2]["id"], "action": "date", "t": items[2]["t"][:8] + "15T09:00"},
                     {"event": days[-1]["id"], "action": "date", "t": days[-1]["t"][:8] + "17T09:00"},
                     {"event": days[0]["id"], "action": "merge", "other": days[1]["id"]},
                     {"event": by["claim"][0]["id"], "action": "merge", "other": by["claim"][1]["id"]}):
            r = self.ines.post(f"/api/profiles/{pid}/edits", json=body, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
        data = json.loads(json.dumps(export.plan(self.db, pid)["data"]))
        first = {s.get("key"): s for s in reversed(data["labs"])}   # (loaded as one import: a key is one series')
        data["labs"] = [s for s in data["labs"] if s.get("key") is None or first[s["key"]] is s]
        pays = {"payments": [{"d": "2026-05-03", "payee": "Lakeside Clinic (fictional)", "amount": 45.0, "key": "csv:p:1"}]}
        return {**data, "outOfPocket": pays, "problems": data.get("problems") or [{"name": "Asthma"}],
                "upcoming": data.get("upcoming") or [{"t": "2027-01-05", "title": "Visit (fictional)"}]}

    def test_any_field_of_an_export_with_a_value_of_another_kind(self):
        """One field at a time of a full export, of any depth, with a value of another kind (fixed seeds): refused by
        importers.check in a sentence, or saved; and saved either way, its records can be shown, exported and undone."""
        base = self.full_export()
        text, rnd, refused = json.dumps(base), random.Random(20261224), 0

        def fields(x, at=()):
            for k, v in x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, list) else ():
                yield (*at, k)
                yield from fields(v, (*at, k))
        parts = {}   # each shape of place (its numbers and ids aside) -> the places of it
        for at in fields({k: v for k, v in base.items() if k not in ("corrections", "imports")}):
            shape = tuple("#" if isinstance(k, int) or str(k).isdigit() else k for k in at)
            if len(at) > 1 and shape not in (("events", "#"), ("events", "#", "id"), ("details", "#")):   # (a record whole)
                parts.setdefault(shape, []).append(at)
        self.assertGreater(len(parts), 100)
        for shape in sorted(parts):
            data, v = json.loads(text), rnd.choice(self.KINDS)
            *way, last = rnd.choice(parts[shape])
            x = data
            for k in way:
                x = x[k]
            x[last] = v
            with self.subTest(shape=shape, v=v):
                said = importers.check({"data": data, "warnings": []}, None, True)
                refused += bool(said)
                self.assertTrue(all(isinstance(s, str) and s for s in said))
                if shape[-1] == "key":   # (an odd key was always refused, and an export says it as it's kept)
                    continue
                if shape[:3] == ("labs", "#", "pts") and len(shape) == 3 and not isinstance(v, (list, type(None))):   # (never saved)
                    self.assertTrue(said)
                    continue
                self.assertEqual(self.what_fails(*self.saved_as_it_is(data, base)), [])
        self.assertGreater(refused, 10)

    def test_what_fails_says_what_does(self):   # the two tests above can fail
        base = self.full_export()
        pid, iid = self.saved_as_it_is(base, base)
        self.db.execute("UPDATE results SET body=? WHERE id=(SELECT MIN(id) FROM results WHERE profile_id=?)", (crypto.enc("["), pid))
        records.forget(pid)
        self.assertEqual([x.split(":")[0] for x in self.what_fails(pid, iid)], ["page", "details", "export"])
        self.assertEqual(self.what_fails(*self.saved_as_it_is(base, base)), [])

    def test_an_export_with_a_value_of_another_kind_is_refused_as_its_uploaded(self):
        """The whole way, the reading in its child process too: the job fails saying which field, and nothing is saved."""
        base = self.full_export()
        for change, said in (({"folded": 3.7}, "its folded must be a list"), ({"sub": ["x"]}, "its sub must be text"),
                             ("journal", "journal 0 must be an object"), ("insurance", "insurance 0: its kind must be text")):
            data = json.loads(json.dumps(base))
            if isinstance(change, str):
                data[change] = {"journal": ["x"], "insurance": [{"kind": ["x"]}]}[change]
            else:
                data["events"][0].update(change)
            pid = self.profile()
            up = self.upload(pid, {"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps(data).encode()})
            jid = self.ines.post(f"/api/profiles/{pid}/uploads/{up}/import", json={}, headers=H).json()["id"]
            end = time.time() + 30
            while (j := self.ines.get(f"/api/profiles/{pid}/jobs/{jid}").json())["state"] not in ("failed", "preview") and time.time() < end:
                time.sleep(0.05)
            self.assertEqual(j["state"], "failed", j)
            self.assertIn(said, j["message"])
            self.assertEqual(records.imports(self.db, pid), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
