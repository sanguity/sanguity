#!/usr/bin/env python3
"""The phone app's More (server/phone_more.py, server/phone_export.py, server/routes_phone_more.py).

- Changes: every correction and decision in words, newest first, one row for those made at once; each undone by the route
  it names, also one whose record is hidden or gone; pages that lose and repeat none.
- Also: what has no screen in the app counted once, in words; every table, kind of record, part and setting is said to have
  a screen, to be counted there or not to be a record.
- The profile: its fields read and set by the app's own checks, no other setting; what removing it takes, and the last backup.
- Removing: the name typed again, that profile alone, the last one too.
- The export: one whole file, one at a time, nothing left whatever stops it, no more memory for photos; of a damaged
  database what can be read, and it says what couldn't.
- Notices: a damaged database, and another time zone, once.
- One profile's names and values are in no other's answer, and nothing is logged of them.

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_more.py
"""
import contextlib, datetime, io, json, logging, os, shutil, tempfile, threading, time, tracemalloc, unittest, urllib.parse, zipfile
from unittest import mock

import test_phone_timeline as tl   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import TMP, client, database, inside
from test_phone_timeline import CLINIC, OUTSIDE, ev, of, profile, put

from server import (atrest, clock, config, cycle_tracking, costplan, crossmatch, crypto, db as dbm, edits, export, followups,   # noqa: E402
                    insurance, journal, journal_photos, med_reminders, medications, phone, phone_backup, phone_export, phone_more, phone_timeline as pt,
                    profiles as prof, records, route_policy as rp, settings, watch_store)
from test_phone_backup import picture   # noqa: E402
from test_phone_key import unmatched   # noqa: E402

NAME, OTHER = "Robin Fairweather", "Olive Marchetti"   # fictional
ROUTES = (("GET", "/api/profiles/{pid}/phone/changes"), ("GET", "/api/profiles/{pid}/phone/also"),
          ("GET", "/api/profiles/{pid}/phone/profile"), ("PUT", "/api/profiles/{pid}/phone/profile"), ("DELETE", "/api/profiles/{pid}"),
          ("POST", "/api/profiles/{pid}/phone/export"), ("DELETE", "/api/profiles/{pid}/phone/export"))


def setUpModule():
    global DB, UID, WHO
    tempfile.tempdir = os.path.join(TMP, "tmp")   # the phone app's own TMPDIR
    os.makedirs(tempfile.tempdir)
    tl.setUpModule()
    DB, UID = tl.DB, tl.UID
    WHO = phone.session(DB)


def tearDownModule():
    tl.tearDownModule()
    tempfile.tempdir = None
    shutil.rmtree(TMP, ignore_errors=True)


def left():
    folder = os.path.join(tempfile.gettempdir(), "export")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class Case(unittest.TestCase):
    maxDiff = 3000

    def setUp(self):
        phone_export.clear()
        phone_more.begins(True)
        for (pid,) in DB.execute("SELECT id FROM profiles").fetchall():
            if pid not in tl.MADE:
                prof.delete_profile(DB, pid)
        put(units={}, dates__timeZone="America/New_York", dates__format="mdy")

    def ok(self, method, path, body=None, status=200):
        r = inside(method, path, body)
        self.assertEqual(r.status_code, status, r.body)
        self.assertLess(len(r.body), 200_000)
        return r.json()

    def no(self, status, said, method, path, body=None):
        r = inside(method, path, body)
        self.assertEqual((r.status_code, r.json()), (status, {"detail": said}))

    def ids(self, pid):
        return {(e["k"], e["title"]): e["id"] for e in json.loads(records.page(DB, pid)[0])["events"]}

    def edit(self, pid, action, event, **more):
        with dbm.transaction(DB):
            return edits.add(DB, pid, UID, action, event, **more)[0]


class Routes(Case):
    def test_none_answers_without_the_mark(self):
        pid = profile(NAME, CLINIC)
        for method, path in ROUTES:
            self.assertIs(rp.PHONE[method, path], rp.ALLOW)
            r = client.request(method, path.replace("{pid}", str(pid)), headers={"X-Sanguity": "1"}, json={"confirm_name": NAME})
            self.assertEqual((r.status_code, r.json()), (404, {"detail": rp.NOT_FOUND_SAID}), (method, path))
        self.assertEqual(DB.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], NAME)

    def test_a_profile_that_isnt_there(self):
        for method, path in ROUTES:
            body = {"confirm_name": NAME} if method == "DELETE" else {"key": "name", "value": "x"}
            self.assertEqual(inside(method, path.replace("{pid}", "999999"), body).status_code, 404, (method, path))


class Changes(Case):
    def changes(self, pid, after=""):
        return self.ok("GET", f"/api/profiles/{pid}/phone/changes?after={urllib.parse.quote(after)}")

    def rows(self, pid):
        out, after = [], ""
        while after is not None:
            got = self.changes(pid, after)
            out, after = out + got["rows"], got["next"]
        return out

    def undo(self, pid, row):
        path = {"edit": "edits", "same": "same"}[row["undo"]["kind"]]
        self.ok("DELETE", f"/api/profiles/{pid}/{path}/{row['undo']['id']}")

    def test_every_kind_in_words_and_its_undo(self):
        pid = profile(NAME, CLINIC, OUTSIDE)
        was, by = json.loads(records.served(DB, pid)), self.ids(pid)
        ref = next(x["ref"] for x in was["possible"] if x["a"]["name"] == "Hemoglobin")
        stay = by["stay", "Hospital stay · Northfield General"]
        self.edit(pid, "hide", by["message", "Iron"])
        self.edit(pid, "rename", by["immunization", "Influenza vaccine"], title="Flu shot")
        self.edit(pid, "date", by["med", "Iron 65 mg"], t="2026-03-07")
        self.edit(pid, "kind", by["letter", "After-visit letter"], k="document")
        self.edit(pid, "merge", by["visit", "Office visit"], other_id=by["visit", "Visit"])
        self.edit(pid, "not_stay", stay)
        self.ok("POST", f"/api/profiles/{pid}/same", {"ref": ref, "same": True}, 201)
        got = self.rows(pid)
        self.assertEqual({r["said"] for r in got}, {
            "Hid “Iron”, Apr 23, 2026", "Renamed “Influenza vaccine” to “Flu shot”", "Date of “Iron 65 mg” changed from Mar 5, 2026 to Mar 7, 2026",
            "“After-visit letter” moved to Document", "“Visit” merged into “Office visit”",
            "“Hospital stay · Northfield General” marked as not a hospital stay",
            "Marked as the same result: Hemoglobin 11.4 g/dL and Hemoglobin 114 g/L"})
        hid = next(r for r in got if r["said"].startswith("Hid"))
        self.assertEqual({k: v for k, v in hid.items() if k not in ("id", "said", "undo")},
                         {"under": "Conversation", "day": clock.today().isoformat(), "again": "Undo shows the record again."})
        self.assertEqual(set(got[0]), {"id", "said", "under", "day", "undo", "again"})
        for r in got:
            self.undo(pid, r)
        self.assertEqual(self.changes(pid), {"rows": [], "next": None, "said": "You haven't changed anything here."})
        now = json.loads(records.served(DB, pid))
        self.assertEqual({k: v for k, v in now.items() if k != "rev"}, {k: v for k, v in was.items() if k != "rev"}, "all as it was")

    def test_a_hidden_record_by_the_name_it_had(self):
        pid = profile(NAME, CLINIC)
        i = self.ids(pid)["message", "Iron"]
        self.edit(pid, "rename", i, title="About iron")
        self.edit(pid, "hide", i)
        self.assertEqual([r["said"] for r in self.rows(pid)], ["Hid “About iron”, Apr 23, 2026", "Renamed “Iron” to “About iron”"])

    def test_a_lab_draw_hidden_keeps_its_results(self):
        pid = profile(NAME, CLINIC)
        self.edit(pid, "hide", self.ids(pid)["lab", "4 lab results"])
        self.assertEqual(self.rows(pid)[0]["under"], "Lab draw · Its results stay in Labs")

    def test_those_made_at_once_are_one(self):
        pid = profile(NAME, of(*(ev(i, "visit", f"2026-03-0{i}T09:00:00", "X-ray") for i in range(1, 5))))
        ids = [i for i, in DB.execute("SELECT id FROM events WHERE profile_id=? ORDER BY id", (pid,))]
        with dbm.transaction(DB):
            edits.add_batch(DB, pid, UID, "rename", ids[0], ids[1:], title="Chest X-ray")
        r, = self.rows(pid)
        self.assertEqual((r["said"], r["under"]), ("Renamed “X-ray” to “Chest X-ray”", "Visit, Mar 1, 2026 · And 3 more like it"))
        self.assertEqual(r["again"], "Undo gives back the name “X-ray”. All 4 are undone together.")
        self.undo(pid, r)
        self.assertEqual(self.rows(pid), [])

    def test_a_rule_kept_for_later_records(self):
        pid = profile(NAME, of(ev(1, "visit", "2026-03-01T09:00:00", "X-ray")))
        i, = [i for i, in DB.execute("SELECT id FROM events WHERE profile_id=?", (pid,))]
        with dbm.transaction(DB):
            edits.add_batch(DB, pid, UID, "kind", i, k="imaging", rule=True)
        r, = self.rows(pid)
        self.assertEqual((r["said"], r["under"]), ("“X-ray” moved to Imaging", "Visit, Mar 1, 2026 · Records added later too"))

    def test_one_whose_record_is_gone_and_one_an_export_brought(self):
        pid = profile(NAME, CLINIC)
        hid = self.edit(pid, "hide", self.ids(pid)["message", "Iron"])
        with dbm.transaction(DB):
            crossmatch.decide(DB, pid, None, "made-up a", "made-up b", False, [{"name": "Sodium", "value": "140", "unit": "mmol/L", "t": "2026-01-02"},
                                                                               {"name": "Sodium", "value": "141", "unit": "mmol/L", "t": "2026-01-02"}])
            DB.execute("DELETE FROM imports WHERE profile_id=?", (pid,))   # as its undo does
            records._bump(DB, pid)
        rows = {r["id"]: r for r in self.rows(pid)}
        r = rows[f"edit-{hid}"]
        self.assertEqual((r["said"], r["under"]), ("Hid “Iron”, Apr 23, 2026", "Conversation · Its record isn't here now"))
        self.assertEqual(r["again"], "Undo takes this off the list. The record is shown again if it's added again.")
        same = next(r for i, r in rows.items() if i.startswith("same"))
        self.assertEqual((same["said"], same["under"]), ("Marked as not the same result: Sodium 140 mmol/L and Sodium 141 mmol/L",
                                                         "Jan 2, 2026 · Came with an export · Its results aren't here now"))
        for r in rows.values():
            self.undo(pid, r)
        self.assertEqual(self.rows(pid), [])

    def test_pages(self):
        pid = profile(NAME, of(*(ev(i, "visit", "2026-03-01T09:00:00", f"Visit {i} " + "long " * 60) for i in range(1, 131))))
        ids = [i for i, in DB.execute("SELECT id FROM events WHERE profile_id=? ORDER BY id", (pid,))]
        for i in ids:
            self.edit(pid, "hide", i)
        first = self.changes(pid)
        self.assertEqual(len(first["rows"]), 50)
        self.undo(pid, first["rows"][-1])   # the one the page ended at goes meanwhile
        self.edit(pid, "rename", ids[0], title="New")
        got = first["rows"] + self.changes(pid, first["next"])["rows"]
        got += self.changes(pid, self.changes(pid, first["next"])["next"])["rows"]
        self.assertEqual((len(got), len({r["id"] for r in got})), (130, 130))
        for after in ("x", "é", "MTIz", "a" * 5000):
            self.no(400, "Start the list again from the top.", "GET", f"/api/profiles/{pid}/phone/changes?after={urllib.parse.quote(after)}")

    def test_what_a_file_may_hold(self):   # an export someone wrote by hand
        pid = profile(NAME, CLINIC)
        with dbm.transaction(DB):
            for n, (action, value) in enumerate((("hide", {}), ("rename", {"was": 3, "title": ["x"]}), ("merge", {"other": "x"}), ("date", {"t": 5}),
                                                 ("result_day", {"was": {"name": {}}, "day": []}), ("kind", {"k": [1]}), ("kind_rule", {"title": None}), ("not_stay", {}))):
                DB.execute("INSERT INTO edits(profile_id, target, target_key, action, value, at) VALUES(?,?,?,?,?,?)",
                           (pid, f"t{n}", crypto.enc(f"made up {n}"), action, crypto.enc(json.dumps(value)), n))
            for n, value in enumerate(({}, {"sides": 4}, {"sides": [1, 2]}, {"sides": [{"name": "<b>x</b>", "t": 4}, {}]})):
                DB.execute("INSERT INTO same_results(profile_id, pair, a_key, b_key, same, value, at) VALUES(?,?,?,?,1,?,?)",
                           (pid, f"p{n}", crypto.enc("a"), crypto.enc("b"), crypto.enc(json.dumps(value)), n))
            records._bump(DB, pid)
        got = self.rows(pid)
        self.assertEqual(len(got), 12)
        for r in got:
            self.assertTrue(r["said"] and "Came with an export" in r["under"], r)
            self.undo(pid, r)


# what's written for test_all_of_it: a watch summary
WATCH = {"metrics": [{"key": "steps", "name": "Steps", "unit": "", "pts": [["2026-03-01", 4000], ["2026-03-02", 5000]]}],
         "exercise": [{"start": "2026-03-01T10:00:00Z", "name": "Walk", "minutes": 30}],
         "ecg": [{"key": "a", "type": "ecg", "t": "2026-03-01T10:00:00Z"}, {"key": "b", "type": "ecg", "t": "2026-03-02T10:00:00Z"},
                 {"key": "c", "type": "irregular_rhythm", "t": "2026-03-02T10:00:00Z"}],
         "bp_readings": [["2026-03-01T10:00:00Z", 120, 80, None, "Cuff", "App"]]}


class Also(Case):
    def also(self, pid):
        got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
        return got["said"], {x["kind"]: x["said"] for x in got["kinds"]}

    def test_all_of_it_once(self):
        pid = profile(NAME, {
            **CLINIC, "outOfPocket": {"payments": [{"d": "2026-03-01", "amount": 20, "payee": "Clinic"}] * 3},
            "familyHistory": [{"relation": "Mother", "conditions": [{"name": "Asthma"}]}], "problems": [{"name": "Anemia", "type": "Problem"}]})
        with dbm.transaction(DB):
            for n in range(2):
                journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": f"Slept well {n}"})
            followups.add(DB, pid, WHO, {"text": "made up"})
            costplan.save_bill(DB, pid, WHO, costplan.check_bill({"service": "2026-03-01", "provider": "Clinic", "amount": 85}))
            insurance.add(DB, pid, WHO, insurance.check({"name": "A made-up plan"}))
        put(pid, person__contacts=[{"name": "Ben", "relationship": "", "phone": "555-0100"}])
        with mock.patch.object(watch_store, "load", lambda db, p: WATCH if p == pid else None):   # weakened: what a watch's import leaves there
            said, got = self.also(pid)
        self.assertEqual(said, "They're in every backup and export.")
        self.assertEqual(got, {"claim": "1 claim", "undated": "1 record without a date", "other": "1 other record", "journal": "2 journal entries",
                               "payments": "3 payments", "bills": "1 bill", "insurance": "1 insurance plan", "family": "1 family history entry",
                               "problems": "1 problem or allergy", "followups": "1 follow-up", "contacts": "1 emergency contact",
                               "workouts": "1 workout", "ecgs": "2 ECGs", "rhythm": "1 irregular rhythm notification",
                               "activity": "2 days of activity data", "readings": "1 reading taken at home"})
        later = tl.ask(pid)["counts"]["later"]
        self.assertEqual(later, 3, "a claim and two journal entries: each is in the list above")

    def test_none(self):
        self.assertEqual(self.ok("GET", f"/api/profiles/{profile(NAME)}/phone/also"), {"said": None, "kinds": []})

    def test_cycle_records_while_its_on(self):
        pid = profile(NAME)
        with mock.patch.object(cycle_tracking, "status", lambda *a: {"count": 5}):   # weakened: as with records from a phone
            self.assertEqual(self.also(pid)[1], {"cycle": "5 cycle records"})

    def test_in_ten_years_the_timelines_later_is_part_of_it(self):
        got = self.ok("GET", f"/api/profiles/{tl.ten_years()}/phone/also")["kinds"]
        n = {x["kind"]: x["n"] for x in got}
        self.assertEqual(tl.ask(tl.ten_years())["counts"]["later"], n.get("claim", 0) + n.get("journal", 0))
        self.assertGreater(n["claim"], 10)
        self.assertEqual(len(n), len(got))

    def test_every_table_part_kind_and_setting_is_somewhere(self):
        tables = {t for t, in DB.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        places = [set(phone_more.ON_SCREEN), set(phone_more.IN_ALSO), set(phone_more.NO_RECORDS)]
        self.assertEqual(sum(map(len, places)), len(set.union(*places)), "each in one")
        self.assertEqual(tables - {t for t in tables if t.startswith("sqlite_")}, set.union(*places))
        self.assertLessEqual({t for t, _, _ in atrest.FIELDS}, set.union(*places))
        self.assertLessEqual(set(phone_more.IN_ALSO.values()), set(phone_more.WORDS))
        kinds = set(pt.KIND_OF) | pt.LATER | {"labitem"}
        self.assertEqual(set(phone_more.EVENTS) | set(pt.KIND_OF) | {"labitem"}, kinds)
        mine = {k for k, d in settings.SETTINGS.items() if d.scope == "profile"}
        self.assertEqual(set(phone_more.SETTINGS_SHOWN) | set(phone_more.SETTINGS_ALSO) | set(phone_more.SETTINGS_LOOKS), mine)


class Profile(Case):
    def get(self, pid):
        return self.ok("GET", f"/api/profiles/{pid}/phone/profile")

    def field(self, pid, key):
        return next(f for f in self.get(pid)["fields"] if f["key"] == key)

    def set(self, pid, key, value):
        return self.ok("PUT", f"/api/profiles/{pid}/phone/profile", {"key": key, "value": value})

    def test_read_and_set(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER)
        got = {f["key"]: f for f in self.get(pid)["fields"]}
        self.assertEqual(list(got), ["name", "birthDate", "sex", "units.lab", "units.weight", "units.temperature", "units.height", "ranges"])
        self.assertEqual([(f["label"], f["said"], f["kind"]) for f in got.values()], [
            ("Name", NAME, "text"), ("Birth date", "Not set", "day"), ("Sex used for reference ranges", "Not set", "choice"),
            ("Lab tests", "As reported", "choice"), ("Weight", "As reported", "choice"), ("Temperature", "As reported", "choice"),
            ("Height", "As reported", "choice"), ("Ranges for results without one", "None", "ranges")])
        self.assertEqual(got["sex"]["options"], [{"value": "", "said": "Not set"}, {"value": "female", "said": "Female"}, {"value": "male", "said": "Male"}])
        self.set(pid, "name", "  Robin F. ")
        self.set(pid, "birthDate", "1980-04-30")
        self.set(pid, "sex", "female")
        f = {f["key"]: f for f in self.set(pid, "units.lab", "si")["fields"]}
        self.assertEqual([(f[k]["said"], f[k]["value"]) for k in ("name", "birthDate", "sex", "units.lab", "units.weight")], [
            ("Robin F.", "Robin F."), ("Apr 30, 1980", "1980-04-30"), ("Female", "female"), ("mmol/L, g/L (SI)", "si"), ("As reported", "reported")])
        self.assertEqual(self.field(other, "name")["said"], OTHER)
        self.assertEqual(self.field(other, "birthDate")["value"], "")
        self.assertEqual(self.field(other, "units.lab")["value"], "si", "the units are the person's, for every profile")
        self.assertEqual(self.field(other, "units.lab")["under"], "For every profile on this phone")

    def test_a_unit_and_a_range_show_in_labs(self):
        pid = profile(NAME, CLINIC, OUTSIDE)
        labs = lambda: {r["name"]: r["value"] for g in self.ok("GET", f"/api/profiles/{pid}/phone/labs")["groups"] for r in g["labs"]}   # noqa: E731
        self.assertEqual((labs()["Glucose"]["unit"], labs()["Magnesium"]["range_said"]), ("mg/dL", None))
        self.assertIn({"name": "Magnesium", "unit": "mg/dL"}, self.field(pid, "ranges")["labs"])
        row = {"lab": "Magnesium", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 1.6, "high": 2.4}
        got = next(f for f in self.set(pid, "ranges", [row])["fields"] if f["key"] == "ranges")
        self.assertEqual((got["said"], got["value"], got["rows"]), ("1 range", [row], ["Magnesium: 1.6 to 2.4 mg/dL"]))
        self.assertEqual((labs()["Magnesium"]["flag_said"], labs()["Magnesium"]["range_said"]), ("High", "Range 1.6–2.4 (range from settings)"))
        self.set(pid, "units.lab", "si")
        self.assertEqual(labs()["Glucose"]["unit"], "mmol/L")
        rows = [{**row, "sex": "female", "ageFrom": 18, "ageTo": 50, "high": None}, {**row, "sex": "male", "ageFrom": 18, "low": None}]
        got = next(f for f in self.set(pid, "ranges", rows)["fields"] if f["key"] == "ranges")
        self.assertEqual(got["rows"], ["Magnesium: 1.6 mg/dL or more, female, ages 18 to 50", "Magnesium: 2.4 mg/dL or less, male, age 18 and over"])

    def test_what_isnt_taken(self):
        pid = profile(NAME)
        path = f"/api/profiles/{pid}/phone/profile"
        for key, value, said in (("name", " ", "Profile names are 1 to 80 characters."), ("birthDate", "1980", "The birth date must be a day, like 1980-04-30."),
                                 ("birthDate", "2999-01-01", "The birth date must be from 1900 to today."), ("ranges", "x", "This must be a list of ranges."),
                                 ("units.lab", "stone", "There's no lab unit called “stone”.")):
            self.no(400, said, "PUT", path, {"key": key, "value": value})
        for key in ("sex", "birthDate", "name", "units.lab", "units.weight", "ranges"):
            for value in (None, 5, {}, [[]], True, "\ud800"):
                self.assertEqual(inside("PUT", path, {"key": key, "value": value}).status_code, 400, (key, value))
        for key in ("theme", "units", "units.x", "person.birthDate", "costs.taxStart", "instance.name", *settings.SETTINGS, None, 4, []):
            self.no(400, "There's no such field here.", "PUT", path, {"key": key, "value": ""})
        for body in ([], None, "x", {}):
            self.assertEqual(inside("PUT", path, body).status_code, 400, body)
        self.assertEqual(self.field(pid, "name")["value"], NAME)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM settings WHERE profile_id=?", (pid,)).fetchone()[0], 0)

    def test_what_removing_takes_and_the_last_backup(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER)
        with dbm.transaction(DB):
            journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
            med_reminders.add(DB, pid, WHO, {"text": "made up", "med": "made-up"})
        self.edit(pid, "hide", self.ids(pid)["message", "Iron"])
        r = self.get(pid)["removing"]
        self.assertEqual(r["said"], "This removes everything in “Robin Fairweather” from this phone: 14 records, 6 lab results, 1 medication reminder, "
                                    "1 journal entry and 1 correction. It can't be undone.")
        self.assertEqual(r["backup"], "No backup has been saved.")
        with dbm.transaction(DB):
            dbm.meta_set(DB, phone_backup.SAVED_META, json.dumps({"at": 1772000000, "revs": {}, "held": phone_backup._held(DB)}))
        self.addCleanup(lambda: DB.execute("DELETE FROM meta WHERE k=?", (phone_backup.SAVED_META,)))
        self.assertEqual(self.get(pid)["removing"]["backup"], "The last backup was saved on Feb 25, 2026, and has everything in this profile.")
        self.set(pid, "sex", "male")
        self.assertEqual(self.get(pid)["removing"]["backup"], "The last backup was saved on Feb 25, 2026. This profile has changed since, so it doesn't have everything.")
        self.assertIn("has everything", self.get(other)["removing"]["backup"])
        self.assertEqual(self.get(other)["removing"]["said"], "This removes “Olive Marchetti” from this phone. Nothing was added to it.")
        self.assertIn("isn't in it", self.get(profile("Ben"))["removing"]["backup"])

    def test_files_are_counted_once(self):
        pid = profile(NAME)
        with dbm.transaction(DB):
            journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Rash"})
        journal_photos.add(DB, pid, UID, picture())
        self.assertIn("1 file", self.get(pid)["removing"]["said"])


class Removing(Case):
    def test_that_one_alone_and_then_the_last(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER, CLINIC)
        for p in (pid, other):
            os.makedirs(prof.profile_dir(p), exist_ok=True)
            crypto.write_file(os.path.join(prof.profile_dir(p), "note.txt"), b"made up")
            with dbm.transaction(DB):
                journal.add(DB, p, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
        path = f"/api/profiles/{pid}"
        for typed in (OTHER, "", NAME.lower(), NAME[:-1]):
            self.no(400, "Type the profile's name exactly to confirm.", "DELETE", path, {"confirm_name": typed})
        was = json.loads(records.served(DB, other))
        self.ok("DELETE", path, {"confirm_name": f"{NAME} "})
        self.assertFalse(os.path.exists(prof.profile_dir(pid)))
        for t in prof.profile_tables(DB):
            self.assertEqual(DB.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0], 0, t)
        self.assertEqual(json.loads(records.served(DB, other)), was)
        self.assertTrue(os.path.exists(os.path.join(prof.profile_dir(other), "note.txt")))
        self.ok("DELETE", f"/api/profiles/{other}", {"confirm_name": OTHER})
        me = self.ok("GET", "/api/me")
        self.assertEqual(([p for p in me["profiles"] if p["id"] not in tl.MADE], me["may_create_profiles"]), ([], True))
        self.assertTrue(self.ok("POST", "/api/profiles", {"name": "Ben"})["id"])

    def test_its_export_goes_with_it(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER, CLINIC)
        self.ok("POST", f"/api/profiles/{other}/phone/export")
        self.ok("DELETE", f"/api/profiles/{pid}", {"confirm_name": NAME})
        self.assertEqual(len(left()), 1, "another's stays")
        self.ok("DELETE", f"/api/profiles/{other}", {"confirm_name": OTHER})
        self.assertEqual(left(), [])


class Made(Case):
    def make(self, pid):
        got = self.ok("POST", f"/api/profiles/{pid}/phone/export")
        return got, os.path.join(tempfile.gettempdir(), got["path"])

    def opened(self, path):
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            return {n: z.read(n) for n in z.namelist()}


class Export(Made):
    def test_the_whole_of_it(self):
        pid = profile(NAME, CLINIC)
        profile(OTHER, OUTSIDE)
        with dbm.transaction(DB):
            journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
        hid = self.edit(pid, "hide", self.ids(pid)["message", "Iron"])
        self.assertTrue(hid)
        self.assertEqual(self.ok("GET", f"/api/profiles/{pid}/phone/profile")["export"], {"said": "Anyone with this file can read these records."})
        got, path = self.make(pid)
        self.assertEqual((set(got), got["said"], got["path"]), ({"path", "name", "said"}, None, f"export/{got['name']}"))
        self.assertRegex(got["name"], r"^sanguity-robin-fairweather-\d{8}\.zip$")
        self.assertEqual(os.stat(path).st_mode & 0o77, 0)
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o77, 0)
        files = self.opened(path)
        data = json.loads(files["data.json"])
        self.assertEqual((len(data["events"]), len(data["journal"]), len(data["corrections"]["edits"])), (17, 1, 1))
        self.assertNotIn(b"Olive", b"".join(files.values()))
        new = profile("Loaded")
        with zipfile.ZipFile(path) as z:
            self.assertIsNotNone(export.import_archive(DB, new, path) if z else None)
        self.assertEqual(len(json.loads(records.served(DB, new))["events"]), len(json.loads(records.served(DB, pid))["events"]))
        self.assertEqual(self.ok("DELETE", f"/api/profiles/{pid}/phone/export"), {"ok": True})
        self.assertEqual(left(), [])

    def test_another_profiles_isnt_cleared_and_a_start_clears_all(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER)
        self.make(pid)
        self.ok("DELETE", f"/api/profiles/{other}/phone/export")
        self.assertEqual(len(left()), 1)
        self.make(other)
        self.assertEqual(len(left()), 1, "the next takes the place of the last")
        phone_export.clear()
        self.assertEqual(left(), [])

    def test_one_at_a_time_and_stopped(self):
        pid, going, go = profile(NAME, CLINIC), threading.Event(), threading.Event()
        real, got = export.stream, []

        def slow(*a, **k):
            for n, piece in enumerate(real(*a, **k)):
                if n == 1:
                    going.set()
                    go.wait(20)
                yield piece
        path = f"/api/profiles/{pid}/phone/export"
        with mock.patch.object(export, "stream", slow):   # weakened: held part-way, for the second request
            t = threading.Thread(target=lambda: got.append(inside("POST", path)))
            t.start()
            self.assertTrue(going.wait(20))
            self.no(409, "An export is already being made.", "POST", path)
            self.ok("DELETE", path)
            go.set()
            t.join(20)
        self.assertEqual((got[0].status_code, got[0].json()), (409, {"detail": "The export was stopped."}))
        self.assertEqual(left(), [])
        self.make(pid)

    def test_too_little_room_and_a_disk_that_fills(self):
        pid = profile(NAME, CLINIC)
        path = f"/api/profiles/{pid}/phone/export"
        with mock.patch.object(phone_backup, "_free", lambda: 1000):   # weakened: the free space there is
            r = inside("POST", path)
        self.assertEqual(r.status_code, 507)
        self.assertIn("There isn't enough space on this phone.", r.json()["detail"])
        self.assertEqual(left(), [])
        for e in (OSError(28, "No space left on device", "/secret/Robin"), OSError(5, "I/O", "/secret/Robin"), MemoryError()):
            with mock.patch.object(phone_export, "_written", side_effect=e), self.assertLogs("sanguity", logging.ERROR) if not isinstance(e, OSError) or e.errno == 5 \
                    else contextlib.nullcontext() as log:   # weakened: a phone that fails as it's written
                r = inside("POST", path)
            self.assertEqual(r.status_code, 507 if getattr(e, "errno", 0) == 28 else 500)
            self.assertNotIn("Robin", r.body.decode() + str(getattr(log, "output", "")))
            self.assertEqual(left(), [])

    def test_ten_years_with_photos_in_little_memory(self):
        pid = tl.ten_years()
        with dbm.transaction(DB):
            entry = journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Rash"})
        for n in range(40):   # 120 MB
            file = f"made-up-{n}"
            os.makedirs(os.path.dirname(journal_photos._path(pid, file)), exist_ok=True)
            crypto.write_file(journal_photos._path(pid, file), os.urandom(3 << 20))
            DB.execute("INSERT INTO journal_photos(profile_id, entry_id, file, type, bytes, created) VALUES(?,?,?,'png',?,0)", (pid, entry, file, 3 << 20))
        records.forget(pid)
        tracemalloc.start()
        try:
            got, path = self.make(pid)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertGreater(os.path.getsize(path), 120 << 20)
        self.assertLess(peak, 100 << 20)
        self.assertIsNone(got["said"])
        prof.delete_profile(DB, tl.MADE.pop())


class Damaged(Made):
    @contextlib.contextmanager
    def copy(self):
        """The database set aside while a damaged one is in its place."""
        kept = os.path.join(TMP, "kept.db")
        DB.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        DB.close()
        shutil.copy(config.DB_PATH, kept)
        try:
            yield
        finally:
            for end in ("-wal", "-shm"):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(config.DB_PATH + end)
            shutil.copy(kept, config.DB_PATH)
            globals()["DB"] = tl.DB = dbm.connect()
            records.forget()

    def test_pages_that_cant_be_read(self):
        pid = profile(NAME, of(*(ev(i, "visit", "2026-03-01T09:00:00", f"Visit {i} " + "x" * 400) for i in range(1, 401)), labs=CLINIC["labs"]))
        with dbm.transaction(DB):
            journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
        size = DB.execute("PRAGMA page_size").fetchone()[0]
        bodies = [b.encode() for b, in DB.execute("SELECT body FROM events WHERE profile_id=? ORDER BY id LIMIT 3 OFFSET 200", (pid,))]
        with self.copy():
            with open(config.DB_PATH, "r+b") as f:
                kept = f.read()
                for page in {kept.index(b) // size for b in bodies}:
                    f.seek(page * size)
                    f.write(b"\xa5" * size)
            self.assertEqual(inside("POST", "/api/phone/backup").status_code, 409)
            got, path = self.make(pid)
            self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: records (visits, reports and the like).")
            data = json.loads(self.opened(path)["data.json"])
            self.assertTrue(380 < len(data["events"]) <= 397, len(data["events"]))   # what those pages held, and no more
            self.assertEqual((len(data["journal"]), len(data["labs"])), (1, 6))
            self.assertEqual(os.listdir(os.path.dirname(path)), [got["name"]], "nothing of the database beside it")

    def test_an_index_that_lost_its_rows(self):
        pid = profile(NAME, CLINIC)
        with self.copy():
            with database() as db:
                names = [n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='events' AND sql IS NOT NULL")]
                for n in names:
                    if " WHERE " not in db.execute("SELECT sql FROM sqlite_master WHERE name=?", (n,)).fetchone()[0]:
                        unmatched(db, n)
            got, path = self.make(pid)
            self.assertEqual(len(json.loads(self.opened(path)["data.json"])["events"]), 17)
            self.assertIsNone(got["said"], "all of it was there")

    def test_what_doesnt_open_and_a_file_thats_gone_bad(self):
        pid = profile(NAME, CLINIC)
        with dbm.transaction(DB):
            entry = journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Rash"})
        for n in range(2):
            file = f"made-up-{n}"
            os.makedirs(os.path.dirname(journal_photos._path(pid, file)), exist_ok=True)
            crypto.write_file(journal_photos._path(pid, file), picture())
            DB.execute("INSERT INTO journal_photos(profile_id, entry_id, file, type, bytes, created) VALUES(?,?,?,'png',9,0)", (pid, entry, file))
        with open(journal_photos._path(pid, "made-up-1"), "r+b") as f:
            f.seek(-1, 2)
            f.write(b"\0")
        got, path = self.make(pid)
        self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: 1 file.")
        self.assertEqual(len([n for n in self.opened(path) if n.startswith("journal/")]), 1)
        i = DB.execute("SELECT MIN(id) FROM events WHERE profile_id=?", (pid,)).fetchone()[0]
        DB.execute("UPDATE events SET body=substr(body, 1, length(body)-8) || 'AAAAAAA=' WHERE id=?", (i,))
        DB.execute("UPDATE imports SET meta='$' WHERE profile_id=?", (pid,))
        got, path = self.make(pid)
        self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: records (visits, reports and the like), "
                                      "where records came from, problems, payments and family history, and 1 file.")
        self.assertEqual(len(json.loads(self.opened(path)["data.json"])["events"]), 16)

    def test_a_file_that_isnt_there_and_watch_data_that_cant_be_read(self):
        pid = profile(NAME, CLINIC)
        with dbm.transaction(DB):
            entry = journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Rash"})
        DB.execute("INSERT INTO journal_photos(profile_id, entry_id, file, type, bytes, created) VALUES(?,?,'gone','png',9,0)", (pid, entry))
        self.assertEqual(self.make(pid)[0]["said"], "Some of this couldn't be read, so it isn't in the file: 1 file.")
        side = watch_store.side_path(pid)
        os.makedirs(os.path.dirname(side), exist_ok=True)
        crypto.write_file(side, json.dumps(WATCH).encode())
        self.assertIn("watch/daily.json", self.opened(self.make(pid)[1]))
        with open(side, "r+b") as f:
            f.seek(-1, 2)
            f.write(b"\0")
        got, path = self.make(pid)
        self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: watch and phone data and 1 file.")
        self.assertEqual(len(json.loads(self.opened(path)["data.json"])["events"]), 17)

    def test_nothing_of_another_profile(self):
        pid = profile(NAME, CLINIC)
        profile(OTHER, of(ev(1, "visit", "2026-01-01", "Marchetti visit")))
        DB.execute("UPDATE events SET body='$' WHERE id=(SELECT MIN(id) FROM events WHERE profile_id=?)", (pid,))
        _, path = self.make(pid)
        self.assertNotIn(b"Marchetti", b"".join(self.opened(path).values()))


TAKEN = of(ev(1, "med", "2026-01-05", "Vitamin D", "", {"type": "med"}))


class Notices(Case):
    ZONE = "Your phone is on another time zone now. Doses stay at the same clock times."

    def said(self):
        return [(x["id"], x["said"]) for x in phone_more.notices(DB, UID)]

    def there(self, zone):
        os.environ["TZ"] = zone
        time.tzset()
        phone_more.begins(True)

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda tz: (os.environ.pop("TZ", None) if tz is None else os.environ.__setitem__("TZ", tz), time.tzset()), os.environ.get("TZ"))
        DB.execute("DELETE FROM meta WHERE k=?", (phone_more.ZONE_META,))

    def test_damaged(self):
        self.assertEqual(self.said(), [])
        phone_more.begins(False)
        self.assertEqual(self.said(), [("damaged", "Some of the records on this phone are damaged. Save what can still be read.")])

    def test_the_start_says_whether_its_damaged(self):
        with open(os.path.join(os.path.dirname(phone_more.__file__), "main.py"), encoding="utf-8") as f:
            start = f.read()
        self.assertLess(start.index("phone.mend_indexes()"), start.index("phone_more.begins(sound)"))

    def schedule(self, pid, **more):
        with dbm.transaction(DB):
            return med_reminders.add(DB, pid, WHO, {"text": "Iron", "med": medications.med_key("Vitamin D"), "from": "2026-01-01", "times": ["08:00"], **more})

    def test_another_zone_once_and_only_with_a_schedule(self):
        self.there("America/New_York")
        pid = profile(NAME, TAKEN)
        self.assertEqual(self.said(), [], "the first opening there is")
        self.there("Asia/Tokyo")
        self.assertEqual(self.said(), [], "no doses to say it of")
        self.schedule(pid)
        self.there("Europe/London")
        self.assertEqual(self.said(), [("zone", self.ZONE)])
        self.assertEqual(self.said(), [("zone", self.ZONE)], "asked twice in one opening")
        self.there("Europe/London")
        self.assertEqual(self.said(), [], "once")

    def test_a_schedule_that_is_over_or_paused(self):
        self.there("America/New_York")
        pid = profile(NAME, TAKEN)
        self.schedule(pid, until="2026-02-01")
        self.said()
        self.there("Asia/Tokyo")
        self.assertEqual(self.said(), [])

    def test_the_clocks_going_forward_is_no_move(self):
        self.there("America/New_York")
        self.schedule(profile(NAME, TAKEN))
        with mock.patch.object(clock, "now", lambda tz=None: datetime.datetime(2026, 1, 5, 9, tzinfo=tz)):   # weakened: the day it is
            self.said()
        phone_more.begins(True)
        with mock.patch.object(clock, "now", lambda tz=None: datetime.datetime(2027, 7, 5, 9, tzinfo=tz)):   # weakened: the day it is
            self.assertEqual(self.said(), [])


class Apart(Case):
    def test_no_answer_names_another_profile_and_nothing_is_logged(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER, of(ev(1, "visit", "2026-01-01", "Marchetti visit"), ev(2, "claim", "2026-01-01", "Marchetti claim")))
        self.edit(other, "hide", self.ids(other)["visit", "Marchetti visit"])
        heard, h = io.StringIO(), None
        h = logging.StreamHandler(heard)
        logging.getLogger().addHandler(h)
        self.addCleanup(logging.getLogger().removeHandler, h)
        for method, path in ROUTES[:3]:
            self.assertNotIn(b"Marchetti", inside(method, path.replace("{pid}", str(pid))).body)
        self.ok("PUT", f"/api/profiles/{pid}/phone/profile", {"key": "name", "value": "Robin Again"})
        self.ok("POST", f"/api/profiles/{pid}/phone/export")
        self.ok("DELETE", f"/api/profiles/{pid}", {"confirm_name": "Robin Again"})
        for word in ("Robin", "Marchetti", "robin", TMP):
            self.assertNotIn(word, heard.getvalue())


if __name__ == "__main__":
    unittest.main()
