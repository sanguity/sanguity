#!/usr/bin/env python3
"""The phone app's More (server/phone_more.py, server/phone_export.py, server/routes_phone_more.py).

- Changes: every correction and decision in words, newest first, one row for those made at once; each undone by the route
  it names, also one whose record is hidden or gone; pages that lose and repeat none.
- Also: what has no screen in the app counted once, in words; every table, kind of record, part and setting is said to have
  a screen, to be counted there or not to be a record.
- The profile: its fields read and set by the app's own checks, no other setting; what removing it takes, and the last backup.
- Removing: the name typed again, that profile alone, the last one too; its name stays in no file.
- The export: one whole file, one at a time, nothing left whatever stops it, no more memory for photos; of a damaged
  database what can be read, and whatever is missing is said, in the answer and in the file: pages, fields and files
  damaged in many ways, the same ones each time.
- One record that doesn't open closes no way out: the profile, its export and its removal answer, every other route says it.
- Notices: a damaged database or record, and another time zone, once.
- One profile's names and values are in no other's answer, and nothing is logged of them.

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_more.py
"""
import collections, contextlib, datetime, io, itertools, json, logging, os, random, re, resource, shutil, sqlite3, tempfile, threading, time, tracemalloc, unittest, urllib.parse, zipfile
from unittest import mock

import test_phone_timeline as tl   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import KEY, ROOT, TMP, client, database, inside, own_name
from test_phone_timeline import CLINIC, OUTSIDE, ev, of, profile, put

from server import (atrest, clock, config, cycle_tracking, costplan, crossmatch, crypto, csvmap, db as dbm, doccat, edits, emergency, export, followups,   # noqa: E402
                    insurance, journal, journal_photos, labmap, lookmarks, med_log, med_reminders, medications, phone, phone_backup, phone_damage, phone_export,
                    phone_more, phone_timeline as pt, plainwords, problems, profiles as prof, records, route_policy as rp, settings, unitchoices, watch_store)
from server.importers import OPTIONAL_KEYS, ccda, common, fhir   # noqa: E402
from test_phone_backup import picture   # noqa: E402
from test_phone_key import start, unmatched   # noqa: E402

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
        phone_more.begins()
        phone._sound = True   # as after a sound start (what a test's own check finds goes with it)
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
                         {"under": "Messages", "day": settings.local_now(DB, UID).date().isoformat(), "again": "Undo shows the record again."})
        self.assertEqual(set(got[0]), {"id", "said", "under", "day", "undo", "again"})
        for r in got:
            self.undo(pid, r)
        self.assertEqual(self.changes(pid), {"rows": [], "next": None, "said": "You haven't changed anything here.", "unread": None})
        now = json.loads(records.served(DB, pid))
        self.assertEqual({k: v for k, v in now.items() if k != "rev"}, {k: v for k, v in was.items() if k != "rev"}, "all as it was")

    def test_the_day_of_a_change_is_the_persons(self):
        """Not UTC's, nor this machine's: at half past midnight in UTC it's still the day before in New York."""
        self.addCleanup(tl.seen_as)
        pid = profile(NAME, CLINIC)
        self.edit(pid, "hide", self.ids(pid)["message", "Iron"])
        for at, zone, day in (("2026-12-25T00:30", "America/New_York", "2026-12-24"), ("2026-12-25T00:30", "Asia/Tokyo", "2026-12-25"),
                              ("2026-12-24T23:30", "America/New_York", "2026-12-24"), ("2026-12-24T23:30", "Asia/Tokyo", "2026-12-25")):
            tl.seen_as(zone=zone)
            DB.execute("UPDATE edits SET at=? WHERE profile_id=?", (int(datetime.datetime.fromisoformat(at + "+00:00").timestamp()), pid))
            self.assertEqual([r["day"] for r in self.rows(pid)], [day], (at, zone))

    def test_a_hidden_record_by_the_name_it_had(self):
        pid = profile(NAME, CLINIC)
        i = self.ids(pid)["message", "Iron"]
        for title, said in ((" ", "Type a title."), ("x" * (edits.TITLE_MAX + 1), f"That title is too long. {edits.TITLE_MAX} characters at most.")):
            with self.assertRaisesRegex(edits.EditError, f"^{re.escape(said)}$"):
                self.edit(pid, "rename", i, title=title)
        self.edit(pid, "rename", i, title="About iron")
        self.edit(pid, "hide", i)
        self.assertEqual([r["said"] for r in self.rows(pid)], ["Hid “About iron”, Apr 23, 2026", "Renamed “Iron” to “About iron”"])

    def test_a_lab_draw_hidden_keeps_its_results(self):
        pid = profile(NAME, CLINIC)
        self.edit(pid, "hide", self.ids(pid)["lab", "4 lab results"])
        self.assertEqual(self.rows(pid)[0]["under"], "Lab results · Its results stay in Labs")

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
        self.assertEqual((r["said"], r["under"]), ("Hid “Iron”, Apr 23, 2026", "Messages · Its record isn't here now"))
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
            "familyHistory": [{"relation": "Mother", "conditions": [{"name": "Asthma"}]}], "problems": [{"name": "Anemia", "type": "Problem"}],
            "upcoming": [{"t": "2026-09-01T10:00", "title": "Eye exam"}]})
        with dbm.transaction(DB):
            for n in range(2):
                journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": f"Slept well {n}"})
            followups.add(DB, pid, WHO, {"text": "made up"})
            costplan.save_bill(DB, pid, WHO, costplan.check_bill({"service": "2026-03-01", "provider": "Clinic", "amount": 85}))
            insurance.add(DB, pid, WHO, insurance.check({"name": "A made-up plan"}))
        put(pid, person__contacts=[{"name": "Ben", "relationship": "", "phone": "555-0100"}])
        with mock.patch.object(watch_store, "load", lambda db, p: WATCH if p == pid else None):   # weakened: what a watch's import leaves there
            said, got = self.also(pid)
        self.assertEqual(said, "Saved, but this version can't show them. They're in every backup and export.")
        self.assertEqual(got, {"claim": "1 claim", "undated": "1 record without a date", "journal": "2 journal entries",
                               "appointments": "1 appointment", "payments": "3 payments", "bills": "1 bill", "insurance": "1 insurance plan", "family": "1 family history entry",
                               "followups": "1 follow-up", "contacts": "1 emergency contact",
                               "workouts": "1 workout", "ecgs": "2 ECGs", "rhythm": "1 irregular rhythm notification",
                               "activity": "2 days of activity data", "readings": "1 reading taken at home"})
        self.assertEqual(phone_more._in_page({"events": [{"k": "x"}]})["other"], 1, "one of a kind that's not known, saved by an earlier version: a file's is a study")
        later = tl.ask(pid)["counts"]["later"]
        self.assertEqual(later, 3, "a claim and two journal entries: each is in the list above")

    def test_none(self):
        self.assertEqual(self.ok("GET", f"/api/profiles/{profile(NAME)}/phone/also"),
                         {"said": None, "kinds": [], "allergies": [], "allergies_said": None, "allergies_none": False, "conditions": [],
                          "conditions_said": None, "unread": None})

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
        self.assertEqual(set(phone_more.PARTS), set(OPTIONAL_KEYS) | {"familyHistory"}, "each part an import can bring")
        self.assertLessEqual({k for k in phone_more.PARTS.values() if k}, set(phone_more.WORDS))
        kinds = set(pt.KIND_OF) | pt.LATER | {"labitem"}
        self.assertEqual(set(phone_more.EVENTS) | set(pt.KIND_OF) | {"labitem"}, kinds)
        mine = {k for k, d in settings.SETTINGS.items() if d.scope == "profile"}
        self.assertEqual(set(phone_more.SETTINGS_SHOWN) | set(phone_more.SETTINGS_ALSO) | set(phone_more.SETTINGS_LOOKS), mine)


def allergy(name, date=None, status="Active", src="Clinic A", **more):
    return {"name": f"Allergy: {name}", "type": "Allergy", "substance": name, "reactions": [], "severity": "", "criticality": "", "status": status, "date": date, "src": src, **more}


def condition(name, date=None, status="Active", src="Clinic A"):
    return {"name": name, "type": "Problem", "status": status, "date": date, "src": src}


class Allergies(Case):
    """What's named of the allergies and conditions: those the emergency card and the doctor summary have, and none passed over in silence."""

    def named(self, *imports, unread=None):
        """(the allergies as (name, day, day_said), what's said of them, the conditions, what's said of those) of a profile with these problems, one import each."""
        pid = profile(NAME, *({"events": [], "problems": list(rows) if isinstance(rows, (list, tuple)) else rows} for rows in imports))
        return self.of(pid, unread)

    def of(self, pid, unread=None):
        got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
        self.assertEqual(got["unread"], unread)
        rows = [None if got[k] is None else [(x["name"], x["day"], x["day_said"]) for x in got[k]] for k in ("allergies", "conditions")]
        if got["allergies"] is not None and unread is None:   # held to the card and the summary themselves
            data = records.assemble(DB, pid) or {}
            data["problems"] = [p for p in data.get("problems") or [] if p.get("type") == "Allergy" or not (problems.none_code(its := {"name": p.get("name")}) or problems._says_none(its))]   # (a condition of none known is none)
            self.assertEqual([r[0] for r in rows[0]], [plainwords.line(phone_more._allergy_said(r)) for r in problems.allergies(data)[0] if plainwords.line(r["name"])])
            self.assertEqual([r[0] for r in rows[1]], emergency.condition_lines(data))
            card = [x["text"] for x in emergency.suggestions(DB, pid, UID) if x["section"] == "allergies"]
            self.assertEqual(len(card), len(rows[0] or problems.none_known(data)))   # weakened: an allergy's own words can begin with "No known" by now (#2112), so it's told by the list; the card has none known only with no allergy
        return rows[0], got["allergies_said"], rows[1], got["conditions_said"]

    def test_each_by_name_with_its_day(self):
        self.assertEqual(self.named([allergy("Penicillin", "2019-04-02"), allergy("Latex"), allergy("Peanut", "2018"), allergy("Bee venom", "2017-06"),
                                     condition("Asthma", "2010-05-01"), condition("Migraine")]),
                         ([("Bee venom", None, "Noted Jun 2017"), ("Latex", None, None), ("Peanut", None, "Noted 2018"), ("Penicillin", "2019-04-02", "Noted Apr 2, 2019")], None,
                          [("Asthma", "2010-05-01", "Since May 1, 2010"), ("Migraine", None, None)], None))
        self.assertEqual(self.named(), ([], None, [], None))
        self.assertEqual(self.named([allergy("Latex", "0001-01-01")], [condition("Asthma", "0001-01-01"), condition("Migraine", "9999")]),
                         ([("Latex", None, None)], None, [("Asthma", None, None), ("Migraine", None, None)], None), "the first day there is means none")
        self.assertEqual(self.named([allergy("Latex", "31 June"), allergy("Zinc", "2019-02-31")])[0], [("Latex", None, None), ("Zinc", None, None)], "no day it can't tell")

    def test_the_reaction_how_bad_it_is_and_a_year_alone(self):
        """As a health summary has them: "2010" is no first of January."""
        with open(os.path.join(ROOT, "tests/fixtures/importers/ccda/harbor-view-ccd/harbor-view-ccd.xml"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('<low value="2010"/>', text)
        for written, day, said in (("2010", None, "Noted 2010"), ("201003", None, "Noted Mar 2010"), ("20100104", "2010-01-04", "Noted Jan 4, 2010")):
            path = os.path.join(TMP, "summary.xml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.replace('<low value="2010"/>', f'<low value="{written}"/>'))
            pid = profile(NAME)
            tl.bring(pid, ccda.parse({"summary.xml": path})["data"], "ccda")
            self.assertEqual(self.ok("GET", f"/api/profiles/{pid}/phone/also")["allergies"],
                             [{"name": "Penicillin G", "reactions_said": "Hives", "severity_said": "Moderate · Criticality: High", "day": day, "day_said": said}])
        for written, kept, said in (("2010", "2010-07-01", "Noted 2010"), ("2010-03", "2010-03-15", "Noted Mar 2010"), ("2010-03-15", "2010-03-15", "Noted Mar 15, 2010")):
            got = common.allergy("Latex", date=kept, written=written)
            self.assertEqual(self.named([got])[0], [("Latex", None if got.get("dated") else kept, said)])
        for odd in (5, "2011", "soon", ["2010"]):   # (a file's own: never another day than the one it's kept by)
            pid = profile(NAME, {"events": [], "problems": [allergy("Latex", "2010-07-01", dated=odd)]})
            self.assertEqual(self.ok("GET", f"/api/profiles/{pid}/phone/also")["allergies"][0]["day_said"], "Noted Jul 1, 2010")
        config.PHONE = False
        self.addCleanup(setattr, config, "PHONE", True)
        self.assertNotIn("dated", common.allergy("Latex", date="2010-07-01", written="2010"), "a server's records are as they were")

    def test_a_condition_of_a_year_alone(self):
        """The same of a condition's day, by a health summary and by a portal's records."""
        with open(os.path.join(ROOT, "tests/fixtures/importers/ccda/maple-grove-ccd/maple-grove-ccd.xml"), encoding="utf-8") as f:
            text = f.read()
        low = '<effectiveTime><low value="%s"/></effectiveTime>'
        self.assertEqual(text.count(low % "20250115"), 2, "the concern's and the condition's own")
        ways = {"ccda": (ccda, "summary.xml", lambda t: text.replace(low % "20250115", low % t.replace("-", ""))),
                "fhir": (fhir, "bundle.json", lambda t: json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": {
                    "resourceType": "Condition", "id": "c1", "code": {"text": "Essential hypertension"}, "onsetDateTime": t}}]}))}
        for kind, (mod, name, made) in ways.items():
            for written, day, said in (("2010", None, "Since 2010"), ("2010-03", None, "Since Mar 2010"), ("2010-01-04", "2010-01-04", "Since Jan 4, 2010")):
                with self.subTest(kind, written=written):
                    path = os.path.join(TMP, name)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(made(written))
                    pid, data = profile(NAME), mod.parse({name: path})["data"]
                    tl.bring(pid, data, kind)
                    got = self.ok("GET", f"/api/profiles/{pid}/phone/also")["conditions"]
                    self.assertEqual([c for c in got if c["name"] == "Essential hypertension"], [{"name": "Essential hypertension", "day": day, "day_said": said}])
                    with mock.patch.object(config, "PHONE", False):   # weakened: read once more as a server reads it, to compare
                        server = mod.parse({name: path})["data"]["problems"]
                    self.assertEqual(server, [{k: v for k, v in p.items() if k != "dated"} for p in data["problems"]], "a server's records are as they were")

    def test_the_overviews_line(self):
        line = lambda *rows: self.ok("GET", f"/api/profiles/{profile(NAME, {'events': [], 'problems': list(rows)})}/phone/overview")["allergies"]   # noqa: E731
        some = [allergy(x) for x in ("Penicillin", "Latex", "Zinc", "Bee venom", "Peanut")]
        self.assertEqual(line(*some[:2]), {"said": "Allergies: Latex, Penicillin"})
        self.assertEqual(line(*some), {"said": "Allergies: Bee venom, Latex, Peanut and 2 more"})
        for none in ((), [allergy("No known allergies")], [allergy("Latex", status="Resolved")], [allergy("Latex", status="Refuted")], [condition("Asthma")]):
            self.assertIsNone(line(*none), "nothing's said: not that there's none")
        self.assertEqual(line(allergy("No known drug allergies except penicillin")), {"said": "Allergies: “No known drug allergies except penicillin”"})

    def line(self, *rows):
        got = self.ok("GET", f"/api/profiles/{profile(NAME, {'events': [], 'problems': list(rows)})}/phone/overview")["allergies"]
        return got and got["said"].removeprefix("Allergies: ")

    def test_the_overviews_line_names_no_nothing(self):
        for name in ("None", "None known", "Not on file", "Unknown", "n/a", "Allergies", "Negative", "Nil", "Nil known", "nkma", "Unknown allergies", "Allergies not recorded"):
            self.assertIsNone(self.line(allergy(name)), name)
            self.assertEqual(self.line(allergy(name), allergy("Latex")), "Latex", name)
            self.assertEqual(self.line(allergy(name, reactions=["Hives"]), allergy("Latex")), "Latex, one without a name (Hives)", name)
        for name in ("No active allergies", "Denies allergies", "Not allergic to latex", "None to latex", "Patient denies any"):
            self.assertEqual(self.line(allergy(name)), f"“{name}”")
        self.assertEqual(self.line(allergy("Nonoxynol"), allergy("Nopal")), "Nonoxynol, Nopal")

    def test_the_overviews_line_has_an_allergy_from_the_problem_list(self):
        self.assertEqual(self.line(condition("Allergy to penicillin")), "“Allergy to penicillin”")
        self.assertEqual(self.line(condition("Allergy to penicillin"), allergy("Latex")), "Latex, “Allergy to penicillin”")
        self.assertEqual(self.line(condition("Peanut anaphylaxis")), "“Peanut anaphylaxis”")
        for name in ("Allergy to penicillin", "Penicillin allergy", "Allergy to Penicillins (disorder)", "Anaphylaxis due to penicillin"):
            self.assertEqual(self.line(condition(name), allergy("Penicillin")), "Penicillin", name)
        self.assertEqual(self.line(condition("Allergy to penicillin"), condition("Penicillin allergy")), "“Allergy to penicillin”", "one of the two")
        self.assertEqual(self.line(condition("Drug allergy (penicillin)"), condition("Drug allergy (latex)"), allergy("Zinc")), "Zinc, “Drug allergy (latex)”, “Drug allergy (penicillin)”")
        self.assertEqual(self.line(condition("No longer allergic to penicillin"), allergy("Penicillin")), "Penicillin, “No longer allergic to penicillin”")
        self.assertEqual(self.line(condition("Allergy to penicillin"), allergy("Penicillin", status="Resolved")), "“Allergy to penicillin”")
        for none in (condition("Allergy to penicillin", status="Resolved"), condition("Allergy to penicillin", status="Refuted"), condition("Allergies"), condition("No known allergies")):
            self.assertIsNone(self.line(none), none)

    def test_the_overviews_line_has_no_disease_from_the_problem_list(self):
        """An allergy that's listed is never put out of the line by a condition, and a condition that names nothing it's to is none."""
        ill = [condition(x) for x in ("Allergic asthma", "Allergic conjunctivitis", "Allergic rhinitis due to pollen", "Allergic contact dermatitis", "Hypersensitivity pneumonitis",
                                      "Dentin hypersensitivity", "Encounter for allergy testing", "Family history of allergy to penicillin", "Allergy to penicillin ruled out",
                                      "Multiple allergies", "Allergic reaction", "Anaphylaxis", "Seasonal allergies", "Allergy to substance (finding)")]
        self.assertEqual(self.line(*ill, allergy("Penicillin")), "Penicillin")
        self.assertIsNone(self.line(*ill))
        self.assertEqual(self.line(*(condition(f"Allergy to {x}") for x in ("ants", "bees", "cats")), allergy("Zinc")), "Zinc, “Allergy to ants”, “Allergy to bees” and 1 more")
        for name in ("Allergic reaction to bee venom", "Anaphylaxis due to peanut", "Hypersensitivity to latex", "Hypersensitivity reaction due to latex", "Allergy status to penicillin", "Personal history of allergy to penicillin", "Shellfish allergy", "Food allergies"):
            self.assertEqual(self.line(condition(name)), f"“{name}”")

    def test_the_overviews_line_names_a_condition_in_doubt(self):
        """Every one with an allergy word, however a record has it, but one that's wholly a disease, a test, somebody else's, ruled out, or names nothing."""
        for name in ("Anaphylactic reaction due to peanuts, initial encounter", "Anaphylactic shock due to shellfish, subsequent encounter",
                    "Anaphylaxis caused by hymenoptera venom", "Allergic reaction caused by penicillin", "Latex allergy, unspecified", "Allergies: penicillin",
                    "Allergy, penicillin", "Penicillin allergic", "Penicillin hypersensitivity", "Penicillin allergy with rash", "Penicillin allergy, childhood",
                    "Peanut anaphylaxis, severe", "Anaphylaxis after bee sting", "Egg allergy with asthma", "Allergy to penicillin, confirmed by testing",
                    "Penicillin allergy (skin test positive)", "Penicillin allergy documented by family", "Allergy to nickel (contact dermatitis)",
                    "Allergic rhinitis and penicillin allergy", "Asthma due to aspirin allergy", "Allergic rhinitis due to pollen, allergy to peanut",
                    "Allergic contact dermatitis due to nickel", "Penicillin allergy; allergy testing", "Family history of asthma, penicillin allergy",
                    "Anaphylaxis to peanut, cardiac cause ruled out", "Allergy to penicillin, sequela (disorder)",
                    "Penicillin allergy not ruled out", "Allergy to penicillin not ruled out", "Penicillin allergy cannot be ruled out",
                    "Penicillin allergy can't be ruled out", "Penicillin allergy couldn't be ruled out", "Penicillin allergy never ruled out",
                    "Penicillin allergy to be ruled out", "Allergy to penicillin yet to be ruled out", "Ruled out asthma; penicillin allergy",
                    "Ruled out cardiac cause, anaphylaxis to peanut", "Anaphylaxis to peanut and cardiac cause ruled out", "Anaphylaxis to peanut cardiac cause ruled out",
                    "Asthma, allergic to penicillin", "Rhinitis, allergic to cats", "Allergic asthma, allergic to penicillin", "Dermatitis, allergic, due to penicillin",
                    "Contact dermatitis, allergic, nickel", "Allergic contact dermatitis, nickel", "Allergic asthma due to aspirin",
                    "Allergic conjunctivitis due to neomycin eye drops", "Allergic rhinitis due to latex", "Allergic rhinitis due to pollen and latex",
                    "Encounter for allergy to penicillin", "Positive penicillin allergy skin test", "Peanut IgE positive on allergy testing", "Allergy test positive",
                    "Allergy testing confirmed",
                    "Family history of asthma and penicillin allergy", "Family history of atopy. Penicillin allergy", "Family history of asthma (penicillin allergy)",
                    "No known drug allergies except penicillin", "Allergies: NKDA, latex", "Allergies reviewed: penicillin"):
            with self.subTest(name):
                self.assertEqual(self.line(condition(name)), f"“{name}”")
        for name in ("Allergic rhinitis", "Allergic rhinitis due to pollen", "Allergic rhinitis due to dust mites", "Allergic rhinitis due to animal hair and dander",
                    "Rhinitis, allergic", "Seasonal allergic rhinitis, unspecified", "Allergic rhinitis, seasonal", "Allergic rhinitis, cause unspecified",
                    "Allergic rhinitis due to other allergen", "Nonallergic rhinitis", "Allergic conjunctivitis", "Allergic rhinoconjunctivitis", "Allergic asthma",
                    "Mild persistent allergic asthma (disorder)", "Allergic dermatitis", "Allergic contact dermatitis", "Allergic contact dermatitis, unspecified",
                    "Hypersensitivity pneumonitis", "Dentin hypersensitivity", "Dentinal hypersensitivity", "Carotid sinus hypersensitivity", "Visceral hypersensitivity",
                    "Encounter for allergy testing", "Allergy test", "Allergy testing, initial encounter", "Allergy test negative", "Allergy shots",
                    "Encounter for allergy immunotherapy", "Family history of allergy to penicillin", "Penicillin allergy ruled out", "Allergy to penicillin ruled out",
                    "Ruled out penicillin allergy",
                    "Allergy", "Allergies", "Multiple allergies", "Allergic reaction", "Allergy, unspecified, initial encounter", "Allergic reaction, subsequent encounter",
                    "No allergies", "No known drug allergies", "Allergies: NKDA", "Allergies: nil", "Allergies: none", "Allergies: no known drug allergies",
                    "Allergies reviewed", "Allergies not recorded"):
            with self.subTest(name):
                self.assertIsNone(self.line(condition(name)))
        for name in ("Anaphylactic reaction due to peanuts, initial encounter", "Peanut allergy, unspecified", "Allergic reaction caused by peanut", "Peanut allergic"):
            self.assertEqual(self.line(condition(name), allergy("Peanut")), "Peanut", name)
        for long in ("a" * 100_000 + " allergy", "asthma due to " * 8000 + "allergy", "Allergy" + ", unspecified" * 8000 + " to latex"):   # (a file's: named, and in no time)
            self.assertEqual(self.line(condition(long)), f"“{phone_more.cut(long, 60)}”")
        self.assertEqual(self.line(condition("No allergy to penicillin"), condition("Penicillin allergy")), "“No allergy to penicillin”, “Penicillin allergy”", "one that says no takes none away")

    def test_the_overviews_line_takes_anaphylaxis_as_severe(self):
        self.assertEqual(self.line(allergy("Bee venom"), allergy("Latex", severity="Severe"), allergy("Peanut", reactions=["Anaphylactic shock"]), allergy("Ant", reactions=["No anaphylaxis"])), "Latex, Peanut, Ant and 1 more")
        self.assertEqual(self.line(condition("Allergy to ants"), condition("Anaphylaxis due to peanut"), allergy("Zinc")), "“Anaphylaxis due to peanut”, Zinc, “Allergy to ants”")
        many = [allergy(x) for x in ("Bee venom", "Latex", "Mango")]
        self.assertEqual(self.line(*many, allergy("Zinc", severity="Severe"), condition("Peanut anaphylaxis")), "Zinc, “Peanut anaphylaxis”, Bee venom and 2 more")
        self.assertEqual(self.line(*many, allergy("Peanut"), condition("Peanut anaphylaxis")), "Peanut, Bee venom, Latex and 1 more", "one that's listed is as severe as the condition says")
        self.assertEqual(self.line(*many, condition("Allergy to peanut"), condition("Peanut anaphylaxis")), "“Peanut anaphylaxis”, Bee venom, Latex and 1 more", "of two to the same, the severe one")

    def test_the_overviews_line_has_the_severe_ones_first(self):
        rows = [allergy("Bee venom"), allergy("Latex"), allergy("Mango", severity="Mild"), allergy("Peanut", criticality="High"), allergy("Zinc", severity="Severe")]
        self.assertEqual(self.line(*rows), "Peanut, Zinc, Bee venom and 2 more")

    def test_the_overviews_line_says_that_some_cant_be_read(self):
        for bad in ({"type": "Allergy"}, allergy("\u200b")):
            self.assertEqual(self.line(allergy("Latex"), bad), "Latex and some that can't be read")
            self.assertEqual(self.line(bad), "some that can't be read")
        self.assertEqual(self.line(*map(allergy, ("A1", "A2", "A3", "A4")), 5), "A1, A2, A3, 1 more and some that can't be read")
        self.assertEqual(self.line(allergy("Latex"), {"type": "Problem", "name": " "}), "Latex", "a condition that can't be is none of these")
        self.assertIsNone(self.line({"type": "Problem", "name": " "}))

    def test_a_reaction_of_none_is_none(self):
        pid = profile(NAME, {"events": [], "problems": [allergy("Latex", reactions=["None"]), allergy("Zinc", reactions=["None", "Hives"]), allergy("None", reactions=["None known"])]})
        self.assertEqual([(x["name"], x["reactions_said"]) for x in self.ok("GET", f"/api/profiles/{pid}/phone/also")["allergies"]], [("Latex", None), ("None", None), ("Zinc", "Hives")])

    def test_one_that_was_taken_back_is_none(self):
        for status in ("Refuted", "refuted", "Entered in Error", "entered-in-error"):
            with self.subTest(status):
                self.assertEqual(self.named([allergy("Penicillin", status=status), condition("Asthma", status=status)]), ([], None, [], None))
        self.assertEqual(self.named([allergy("Penicillin", status="Refuted", src="A")], [allergy("Penicillin", src="B")])[0], [("Penicillin", None, None)], "refuted by one, held by another")
        self.assertEqual(self.named([allergy("Penicillin", status=""), allergy("Latex", status="unconfirmed")])[0], [("Latex", None, None), ("Penicillin", None, None)])

    def test_one_that_ended_is_said_apart(self):
        got = self.named([allergy("Penicillin"), allergy("Sulfa", status="Resolved"), allergy("Latex", status="Inactive"),
                          condition("Asthma"), condition("Pneumonia", "2011-01-02", status="Resolved"), condition("Strep throat", status="Inactive")])
        self.assertEqual(got, ([("Penicillin", None, None)], "Recorded as resolved or inactive: Latex, Sulfa.",
                               [("Asthma", None, None)], "Recorded as not current: Pneumonia (Resolved), Strep throat (Inactive)."))
        self.assertEqual(self.named([allergy("Sulfa", status="Resolved")], [allergy("SULFA", "2020-01-02")]), ([("SULFA", "2020-01-02", "Noted Jan 2, 2020")], "SULFA is also recorded as resolved by Clinic A.", [], None),
                         "held by one source still: named once, as it stands")

    def test_one_that_ended_by_some_records_only(self):
        got = self.named([allergy("Penicillin", src="A"), allergy("Latex", src="A"), condition("Asthma", src="A"), condition("Gout")],
                         [allergy("penicillin", status="Resolved", src="B"), allergy("Penicillin", status="Inactive", src="C"), allergy("Latex", status="inactive", src=""),
                          condition("asthma", status="Resolved", src="B"), condition("Asthma", status="resolved", src="C"), condition("Asthma", status="Refuted", src="D")])
        self.assertEqual((got[1], got[3]), ("Latex is also recorded as inactive. Penicillin is also recorded as resolved by B and as inactive by C.", "Asthma is also recorded as resolved by B, C."))
        self.assertEqual(([x[0] for x in got[0]], [x[0] for x in got[2]]), (["Latex", "Penicillin"], ["Asthma", "Gout"]), "listed all the same")

    def test_no_allergy_record_goes_unsaid(self):
        """Every mix of these, two and three at a time: each that isn't taken back is named, one that ended as that; and none are known only where every one says just that."""
        more = "No known drug allergies except penicillin"
        kinds = [allergy(name, status=status, src=src) for name, src in (("Latex", "A"), ("latex", "B"), ("No known allergies", "A"), ("No known drug allergies", "B"), ("NKFA", "A"), (more, "A"), (more, "B"))
                 for status in ("Active", "Resolved")]
        kinds += [allergy("Dust", code="716186003"), allergy("Latex", status="Refuted"), allergy(more, status="Entered in error"), condition("Asthma"), condition("No known allergies", src="C"),
                  condition("Allergy to penicillin", status="Resolved"), condition("Allergy to penicillin", src="B"), condition("Anaphylaxis", status="Resolved")]

        def answer(rows):
            with (mock.patch.object(records, "made", lambda *a: phone_more._problems({"problems": list(rows)}, ())),   # weakened: thousands of mixes, answered without saving each; the tests around ask the whole way
                  mock.patch.object(phone_more, "_seen", lambda db, pid, tables, make: (make(DB), None)),   # weakened: as above
                  mock.patch.object(phone_more, "_dates", lambda *a: None)):   # weakened: as above
                got, unread = phone_more._named(DB, 0, UID)
            self.assertFalse(unread)
            return got
        for n in (1, 2, 3):
            for rows in itertools.combinations(kinds, n):
                got = answer(rows)
                listed, said = [x["name"].casefold() for x in got["allergies"]], got["allergies_said"] or ""
                now, _, ended = said.partition("Recorded as resolved or inactive: ")
                known, none = [p for p in rows if p["status"] not in ("Refuted", "Entered in error")], True
                for p in known:
                    name, wholly = p["name"].removeprefix("Allergy: "), p["name"].endswith(("No known allergies", "No known drug allergies", "NKFA"))
                    none &= wholly if p["type"] == "Allergy" else name in ("Asthma", "No known allergies")
                    if p["type"] != "Allergy" and not wholly:
                        continue
                    if p["status"] == "Resolved":
                        there = name.casefold() in [x.strip("“”") for x in ended.casefold().rstrip(".").split(", ")] or name.casefold() in listed and "is also recorded as resolved" in now and p["src"] in now.rpartition(" by ")[2]
                    else:
                        there = name.casefold() in listed or (re.search(rf"{name} \(as recorded by (?:\w, )*{p['src']}\b", now) if wholly else f"“{name}”" in now)
                    self.assertTrue(there, (rows, got))
                self.assertFalse(got["allergies_none"] and not none, (rows, got))
                if none and any(p["type"] == "Allergy" for p in known) and all(p["status"] == "Active" for p in known):
                    self.assertTrue(got["allergies_none"], (rows, got))
                self.assertFalse({"no known allergies", "no known drug allergies", "nkfa"} & {*listed, *(x["name"].casefold() for x in got["conditions"])}, (rows, got))

    def test_none_known_is_no_allergy(self):
        self.assertEqual(self.named([allergy("No known allergies", "2020-01-02")]), ([], "No known allergies (as recorded by Clinic A).", [], None))
        self.assertEqual(self.named([allergy("NKDA", src="")])[:2], ([], "NKDA (as recorded)."))
        self.assertEqual(self.named([allergy("Dust", code="716186003")])[:2], ([("Dust", None, None)], None), "a substance is an allergy whatever its code, as on the card")   # weakened: a code of none known beside a named substance no longer says there's none (#2112)
        self.assertEqual(self.named([allergy("No known allergies")], [allergy("Penicillin", src="B")])[:2],
                         ([("Penicillin", None, None)], "No known allergies (as recorded by Clinic A)."), "beside one that is, whose words they are")
        self.assertEqual(self.named([allergy("No known allergies"), allergy("NKDA", src="B")], [allergy("no known allergies", src="C")])[1],
                         "No known allergies (as recorded by Clinic A, C); NKDA (as recorded by B).")
        self.assertEqual(self.named([condition("No known allergies"), condition("Asthma")]), ([], "No known allergies (as recorded by Clinic A).", [("Asthma", None, None)], None),
                         "recorded as a condition")
        self.assertEqual(self.named([allergy("No known allergies")], [allergy("Sulfa", status="Resolved")])[:2],
                         ([], "No known allergies (as recorded by Clinic A). Recorded as resolved or inactive: Sulfa."))

    def test_a_record_of_none_that_says_more_is_said_as_written(self):
        """It's an allergy's: listed in its own words, a line too many being the smaller fault (#2112)."""
        self.assertEqual(self.named([allergy("No known drug allergies"), allergy("No known drug allergies except penicillin", src="B")])[:2],
                         ([("No known drug allergies except penicillin", None, None)], "No known drug allergies (as recorded by Clinic A)."))   # weakened: listed, where it was only said
        self.assertEqual(self.named([allergy("No known drug allergies except penicillin"), allergy("Latex")])[:2],
                         ([("Latex", None, None), ("No known drug allergies except penicillin", None, None)], None))   # weakened: listed, where it was only said
        rash = {**allergy("No known allergies"), "reactions": ["Rash"]}
        self.assertEqual(self.named([rash, allergy("NKDA", src="B")])[:2], ([("No known allergies (Rash)", None, None)], "NKDA (as recorded by B)."), "one that gives a reaction is an allergy's")
        self.assertEqual(self.named([allergy("No known drug allergies except penicillin", status="Resolved")])[:2], ([], "Recorded as resolved or inactive: “No known drug allergies except penicillin”."))

    def test_a_reaction_beside_a_name_that_says_none(self):
        """An allergy whose words name nothing, or say that none is known, is said with its reactions as the emergency card has them; another by its name."""
        with_ = lambda name, *reactions, **more: {**allergy(name, **more), "reactions": [*reactions]}   # noqa: E731
        for name, want in (("NKDA", "NKDA (Hives, Rash)"), ("No known allergies", "No known allergies (Hives, Rash)"), ("None", "None (Hives, Rash)"), ("No reported allergies", "No reported allergies (Hives, Rash)"),
                           ("716186003", "No known allergies (Hives, Rash)"), ("Penicillin", "Penicillin"), ("No known drug allergies except penicillin", "No known drug allergies except penicillin")):
            with self.subTest(name):
                pid = profile(NAME, {"events": [], "problems": [with_(name, "Hives"), with_(name, "Rash", src="B")]})
                got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
                self.assertEqual(([x["name"] for x in got["allergies"]], got["allergies_said"], got["allergies_none"]), ([want], None, False))
                if "(" in want and name != "716186003":   # (the card has a code as it's written)
                    self.assertEqual([x["text"] for x in emergency.suggestions(DB, pid, UID) if x["section"] == "allergies"], [want])
                quoted = f"“{want}”" if want.startswith(("No known", "NK")) else want
                self.assertEqual(self.named([with_(name, "Hives", status="Resolved"), with_(name, "Rash", status="Inactive")])[:2], ([], f"Recorded as resolved or inactive: {quoted}."))
                got = self.ok("GET", f"/api/profiles/{profile(NAME, {'events': [], 'problems': [with_(name, 'Hives', 'Rash'), allergy(name, status='Resolved'), with_(name, 'Hives', status='Resolved', src='B')]})}/phone/also")
                self.assertIn(f"{want} is also recorded as resolved by ", got["allergies_said"])

    def test_the_words_noted_beside_a_name_that_says_none(self):
        """A record of none known that's listed for the words beside it is said with them, as the emergency card and the doctor summary have it."""
        noted = {**allergy("No known allergies"), "note": "Avoid penicillin"}
        want = "No known allergies (noted: Avoid penicillin)"
        self.assertEqual(self.named([noted]), ([(want, None, None)], None, [], None))
        got = self.ok("GET", f"/api/profiles/{(pid := profile(NAME, {'events': [], 'problems': [noted]}))}/phone/also")
        self.assertFalse(got["allergies_none"])
        self.assertEqual([x["text"] for x in emergency.suggestions(DB, pid, UID) if x["section"] == "allergies"], [want])
        self.assertEqual(self.named([{**noted, "status": "Resolved"}])[:2], ([], f"Recorded as resolved or inactive: “{want}”."))
        rash = self.named([{**noted, "reactions": ["Rash"]}])[0]
        self.assertEqual(rash, [(want + " (Rash)", None, None)])
        self.assertEqual(self.named([{**allergy("Keine Allergien bekannt", code="716186003"), "note": "Avoid penicillin", "reactions": ["Rash"]}])[0],
                         [("Keine Allergien bekannt (noted: Avoid penicillin) (Rash)", None, None)])
        data = {"events": [], "problems": [noted]}
        self.assertEqual(phone_more._problems(data, ())["line"], [f"“{want}”"])

    def test_none_known_as_a_condition(self):
        """Its words alone say so: it's no condition. One with more in it stays one."""
        for name in ("No Known Active Allergies", "NKDA", "No known allergies.", "NKDA (No known drug allergies)"):
            self.assertEqual(self.named([condition(name), condition("Asthma")]), ([], f"{name} (as recorded by Clinic A).", [("Asthma", None, None)], None), name)
        for name in ("No known drug allergies except penicillin", "None", "Unknown", "NKDA; latex"):
            self.assertEqual(self.named([condition(name)]), ([], None, [(name, None, None)], None), name)

    def test_two_sources_that_say_one(self):
        got = self.named([allergy("Penicillin", "2019-04-02", src="A"), condition("Asthma", "2012-01-01", src="A")],
                         [allergy("penicillin", "2021-05-06", src="B"), condition("ASTHMA", "2010-01-01", src="B")])
        self.assertEqual(got, ([("Penicillin", "2021-05-06", "Noted May 6, 2021")], None, [("Asthma", "2010-01-01", "Since Jan 1, 2010")], None))

    def test_a_row_that_cant_be_read_is_said(self):
        good = [allergy("Penicillin"), condition("Asthma")]
        for bad in ("Latex", 5, {"type": "Allergy"}, allergy(""), {"type": "Allergy", "name": "\u202e"}, {"type": "Allergy", "name": {"x": 1}}, {"type": ["Allergy"], "name": "Latex"},
                    {"type": "Problem", "name": " "}, {**allergy("Latex"), "status": ["Refuted"]}):
            with self.subTest(str(bad)[:40]):
                got = self.named([bad, *good], unread=phone_more.UNREAD_SAID)
                self.assertIn(("Penicillin", None, None), got[0])
                self.assertIn(("Asthma", None, None), got[2])
        self.assertEqual(self.named("Penicillin", good, unread=phone_more.UNREAD_SAID)[0], [("Penicillin", None, None)])
        self.assertEqual(self.named([allergy("No known allergies"), {"type": "Allergy"}], unread=phone_more.UNREAD_SAID)[:2], ([], None),
                         "that there's none isn't said beside one that can't be read")
        self.assertEqual(self.named([{"type": "Allergy", "status": "Refuted"}])[:2], ([], None), "one taken back needs no name")

    def test_an_import_that_doesnt_open_beside_one_that_does(self):
        pid = profile(NAME, {"events": [], "problems": [allergy("Latex"), allergy("No known allergies")]}, {"events": [], "problems": [allergy("Penicillin")]})
        i, was = DB.execute("SELECT id, meta FROM imports WHERE profile_id=? ORDER BY id LIMIT 1", (pid,)).fetchone()
        DB.execute("UPDATE imports SET meta=? WHERE id=?", (was[:-8] + "AAAAAAA=", i))
        records.forget(pid)
        self.assertEqual(self.of(pid, phone_more.UNREAD_SAID)[:2], ([("Penicillin", None, None)], None))
        DB.execute("UPDATE imports SET meta=? WHERE id=?", (was, i))
        records.forget(pid)
        self.assertEqual([x[0] for x in self.of(pid)[0]], ["Latex", "Penicillin"])

    def test_nothing_known_isnt_none(self):
        pid = profile(NAME, {"events": [], "problems": [allergy("Penicillin")]})
        with mock.patch.object(phone_damage, "readable", side_effect=sqlite3.DatabaseError("made up")):   # weakened: a database nothing can be made of
            with mock.patch.object(phone_damage, "unread", lambda *a: {"imports"}):   # weakened: the same
                got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
        self.assertEqual((got["allergies"], got["conditions"], got["allergies_none"], got["unread"]), (None, None, False, phone_more.UNREAD_SAID))

    def test_a_count_thats_known_stays_where_the_names_arent(self):
        pid = profile(NAME, {"events": [], "problems": [allergy("Penicillin"), allergy("NKDA"), condition("Asthma")]})
        lists = {"allergies": [], "allergies_said": None, "allergies_none": False, "conditions": [], "conditions_said": None}
        for gone, kinds in ((("allergies", "conditions"), {"allergies", "no_allergies", "conditions"}), (("allergies",), {"allergies", "no_allergies"}), (("conditions",), {"conditions"}), ((), set())):
            with mock.patch.object(phone_more, "_named", lambda *a, g=gone: ({**lists, **dict.fromkeys(g)}, bool(g))):   # weakened: names that can't be told where the counts can
                got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
            self.assertEqual({x["kind"]: x["n"] for x in got["kinds"]}, dict.fromkeys(kinds, 1), gone)

    def test_only_that_none_are_known(self):
        none, more = allergy("No known allergies"), "No known drug allergies except penicillin"
        for want, *rows in ((True, none), (True, allergy("NKDA", src="")), (True, none, allergy("No known food allergies", src="B")), (True, none, allergy("Latex", status="Refuted")),
                            (True, none, condition("Asthma")), (False,), (False, condition("Asthma")), (False, none, allergy("Penicillin")), (False, allergy("Penicillin")),
                            (False, allergy(more)), (False, none, allergy(more, src="B")), (False, allergy("Dust", code="716186003")),
                            (False, none, allergy("Sulfa", status="Resolved")), (False, allergy("Sulfa", status="Resolved")), (False, none, condition("Allergy to penicillin")),
                            (False, none, condition("Allergy to penicillin", status="Resolved")), (False, none, allergy(more, status="Inactive", src="B")), (False, allergy(more, status="Resolved")),
                            (True, condition("No known allergies")), (True, none, condition("Allergy to penicillin", status="Refuted")),
                            (False, none, {"type": "Allergy"}), (False, none, {"type": "Problem"}), (False, none, 5)):
            with self.subTest(rows):
                pid = profile(NAME, {"events": [], "problems": rows})
                self.assertIs(self.ok("GET", f"/api/profiles/{pid}/phone/also")["allergies_none"], want)

    def test_counted_apart(self):
        """In what's removed, each once; in the list of what has no screen only those that aren't named beside it."""
        pid = profile(NAME, {"events": [], "problems": [allergy("Penicillin"), allergy("penicillin", src="B"), allergy("Sulfa", status="Resolved"), condition("Asthma")]})
        self.assertIn(": 2 allergies and 1 condition.", self.ok("GET", f"/api/profiles/{pid}/phone/profile")["removing"]["said"])
        got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
        self.assertEqual((got["said"], got["kinds"]), (None, []))
        pid = profile(NAME, {"events": [], "problems": [allergy("NKDA"), allergy("Latex", status="Refuted"), {"type": "Problem"}]})
        self.assertIn(": 1 record of no known allergies and 2 allergies and conditions taken back or without a name.", self.ok("GET", f"/api/profiles/{pid}/phone/profile")["removing"]["said"])
        got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
        self.assertEqual((got["said"], [(x["kind"], x["n"]) for x in got["kinds"]]), (phone_more.ALSO_SAID, [("taken_back", 2)]))

    def test_what_counts_as_a_record_of_none(self):
        for want, *rows in ((": 1 allergy.", allergy("Dust", code="716186003")),   # (a substance, whatever its code)
                            (": 1 record of no known allergies.", condition("No known allergies")), (": 1 record of no known allergies.", allergy("NKFA"))):
            pid = profile(NAME, {"events": [], "problems": rows})
            self.assertIn(want, self.ok("GET", f"/api/profiles/{pid}/phone/profile")["removing"]["said"], rows)

    def test_a_record_of_none_whose_name_is_its_code(self):
        """Said with the words of the code, never its number: a file that has no words of its own writes that. So is one with no name."""
        for row in (allergy("409137002", code="409137002"), allergy("409137002"), {"type": "Allergy", "code": "409137002", "status": "Active", "src": "Clinic A"}):
            pid = profile(NAME, {"events": [], "problems": [row]})
            got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
            self.assertEqual([got[k] for k in ("allergies", "allergies_said", "allergies_none", "unread")], [[], "No known drug allergies (as recorded by Clinic A).", True, None])   # weakened: a code's words alone say that none is known (#2112)
            pid = profile(NAME, {"events": [], "problems": [{**row, "status": "Resolved"}, allergy("Latex")]})
            got = self.ok("GET", f"/api/profiles/{pid}/phone/also")
            self.assertEqual(([x["name"] for x in got["allergies"]], got["allergies_said"]), (["Latex"], "Recorded as resolved or inactive: “No known drug allergies”."))

    def test_counted_as_its_listed(self):
        """What the list has is counted as an allergy, and what only says that none is known as that, whatever words either has: in the headline, in what's
        removed and where the names can't be told."""
        alone = ("No Known Active Allergies", "No known allergies.", "No Known Allergies (NKA)", "No allergies on file", "NKDA - no known drug allergies", "No known allergy (situation)", "No drug allergies")
        more = ("No known drug allergies except penicillin", "None", "Allergies", "No known allergies to penicillin", "No reported allergies")
        code = {"code": "716186003"}
        none, one = "1 record of no known allergies", "1 allergy"
        for want, *rows in (*((none, allergy(w)) for w in alone), *((one, allergy(w)) for w in more), (one, allergy(more[0], status="Resolved")), (one, allergy(more[0], **code)),
                            (none, {"type": "Allergy", **code, "status": "Active"}), (none, allergy("None", **code)), (none, allergy("No reported allergies", **code)),
                            (none, allergy("716186003", **code)), (none, allergy("409137002")), (one, {**allergy("NKDA"), "reactions": ["Rash"]}), (none, {**allergy("NKDA"), "reactions": ["None"]}),
                            ("7 records of no known allergies", *map(allergy, alone)), ("5 allergies", *map(allergy, more)), (one, allergy(more[0]), allergy(more[0], src="B")),
                            ("2 allergies and 2 records of no known allergies", allergy("Latex"), allergy("NKDA"), allergy(alone[0]), allergy(more[0])),
                            ("1 allergy or condition taken back or without a name", allergy(alone[0], status="Refuted"))):
            with self.subTest(want, n=len(rows), name=rows[0].get("name")):
                pid = profile(NAME, {"events": [], "problems": rows})
                self.assertEqual(self.ok("GET", f"/api/profiles/{pid}/phone/overview")["headline"], f"{want} so far")
                self.assertIn(f": {want}.", self.ok("GET", f"/api/profiles/{pid}/phone/profile")["removing"]["said"])
                got, n = self.ok("GET", f"/api/profiles/{pid}/phone/also"), phone_more.problem_counts({"problems": rows})
                self.assertEqual((got["unread"], got["allergies_none"]), (None, bool(n["no_allergies"] and not n["allergies"])))
                if all(p.get("status") == "Active" for p in rows):
                    self.assertEqual(len(got["allergies"]), n["allergies"])
                    if not {"No drug allergies", *problems.NKA_CODES} & {p.get("substance") for p in rows}:   # (the card has these as they're written)
                        self.assertEqual([x["name"] for x in got["allergies"]], [phone_more._allergy_said(x) for x in problems.allergies({"problems": rows})[0]])
                        card = [x["text"] for x in emergency.suggestions(DB, pid, UID) if x["section"] == "allergies"]
                        self.assertEqual(len(card), n["allergies"] or len(problems.none_known({"problems": rows})))
                    self.assertTrue(problems.has_allergy({"problems": rows}) or not n["allergies"], "an export has one too")
        gone = {"allergies": None, "allergies_said": None, "allergies_none": False, "conditions": [], "conditions_said": None}
        pid = profile(NAME, {"events": [], "problems": [allergy(more[0]), allergy(alone[0])]})
        with mock.patch.object(phone_more, "_named", lambda *a: (gone, True)):   # weakened: names that can't be told where the counts can
            self.assertEqual([x["said"] for x in self.ok("GET", f"/api/profiles/{pid}/phone/also")["kinds"]], [one, none])

    def test_no_limit_and_none_hidden(self):
        many = [allergy(f"Substance {i:03d}") for i in range(400)]
        pid = profile(NAME, CLINIC, {"events": [], "problems": many})
        for e in self.ids(pid).values():
            if e < edits.SYNTH_BASE:
                self.edit(pid, "hide", e)
        self.assertEqual(len(self.of(pid)[0]), 400)

    def test_a_name_from_outside_is_one_plain_line(self):
        self.assertEqual(self.named([allergy("Peni\u202ecillin\n<b>x</b>")])[0], [("Penicillin <b>x</b>", None, None)])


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

    def test_a_ranges_numbers_are_said_whole(self):
        pid = profile(NAME, CLINIC)
        row = {"lab": "Platelets", "unit": "/uL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 150000.5, "high": 1234567.25}
        rows = [row, {**row, "lab": "Zinc", "low": 0.00012, "high": 5.0}, {**row, "lab": "Iron", "low": 7, "high": None}]
        got = next(f for f in self.set(pid, "ranges", rows)["fields"] if f["key"] == "ranges")
        self.assertEqual(got["rows"], ["Platelets: 150000.5 to 1234567.25 /uL", "Zinc: 0.00012 to 5 /uL", "Iron: 7 /uL or more"])

    def test_what_isnt_taken(self):
        pid = profile(NAME)
        path = f"/api/profiles/{pid}/phone/profile"
        for key, value, said in (("name", " ", "Type a name."), ("birthDate", "1980", "The birth date must be a day, like 1980-04-30."),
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
        self.no(400, "That name is too long. 80 characters at most.", "PUT", path, {"key": "name", "value": "x" * 81})
        row = {"lab": "Ferritin", "unit": "ng/mL", "sex": "any", "ageFrom": 18, "ageTo": 50, "low": 20, "high": 200}
        self.no(400, "Two ranges for Ferritin cover the same ages. Change the ages of one.", "PUT", path, {"key": "ranges", "value": [row, {**row, "ageFrom": 40, "ageTo": None}]})
        self.assertEqual(self.field(pid, "name")["value"], NAME)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM settings WHERE profile_id=?", (pid,)).fetchone()[0], 0)

    def test_what_removing_takes_and_the_last_backup(self):
        pid, other = profile(NAME, CLINIC), profile(OTHER)
        with dbm.transaction(DB):
            journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
            med_reminders.add(DB, pid, WHO, {"text": "made up", "med": "made-up"})
        self.edit(pid, "hide", self.ids(pid)["message", "Iron"])
        r = self.get(pid)["removing"]
        self.assertEqual(r["said"], "It can't be undone. This removes everything in “Robin Fairweather” from this phone: 14 records, 6 lab results, 1 medication reminder, "
                                    "1 journal entry and 1 correction.")
        self.assertEqual(r["confirm"], "Type “Robin Fairweather” to remove these records.")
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


class TwoOfOneName(Case):
    """Each person on the phone has a name of their own."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(phone_more, "own_name", own_name))   # weakened: the real one back (test_phone_mode.setUpModule)

    def test_a_new_one(self):
        self.ok("POST", "/api/profiles", {"name": "Theo Zz"})
        for name in ("Theo Zz", " theo  ZZ ", "THEO ZZ"):
            self.no(409, "There's already a Theo Zz on this phone. Give this one another name, like “Theo Zz B.”.", "POST", "/api/profiles", {"name": name})
        self.ok("POST", "/api/profiles", {"name": "Theo Zz B."})
        self.no(409, "There's already a Theo Zz on this phone. Give this one another name, like “Theo Zz C.”.", "POST", "/api/profiles", {"name": "Theo Zz"})
        self.ok("POST", "/api/profiles", {"name": "Anna Zz"})
        self.no(409, "There's already an Anna Zz on this phone. Give this one another name, like “Anna Zz B.”.", "POST", "/api/profiles", {"name": "anna zz"})

    def test_that_looks_the_same(self):
        self.ok("POST", "/api/profiles", {"name": "José Zz"})
        for name in ("José\u200b Zz", "Jo\u2060sé Zz", "Jo\u00adsé Zz", "José Zz\u3164", "Ｊｏｓé Ｚｚ", "Jose\u0301 Zz", "\ufeffJosé\u2800 Zz"):
            with self.subTest(ascii(name)):
                self.no(409, "There's already a José Zz on this phone. Give this one another name, like “José Zz B.”.", "POST", "/api/profiles", {"name": name})
        self.ok("POST", "/api/profiles", {"name": "Jose Zz"})

    def test_a_name_that_doesnt_show(self):
        pid = self.ok("POST", "/api/profiles", {"name": "Ida Zz"})["id"]
        for name in ("\u200b", "\u3164\u2800", "\u2060 \u00ad", "\ufeff\uffa0", "\u200e\u200d"):
            with self.subTest(ascii(name)):
                self.no(400, "Type a name.", "POST", "/api/profiles", {"name": name})
                self.no(400, "Type a name.", "PUT", f"/api/profiles/{pid}/phone/profile", {"key": "name", "value": name})

    def test_a_suggestion_can_be_used(self):
        long_ = "Zz" * 40
        self.ok("POST", "/api/profiles", {"name": long_})
        said = inside("POST", "/api/profiles", {"name": long_}).json()["detail"]
        other = re.search("like “(.*)”", said)[1]
        self.assertLessEqual(len(other), 80)
        self.ok("POST", "/api/profiles", {"name": other})

    def test_a_new_name(self):
        a, b = (self.ok("POST", "/api/profiles", {"name": n})["id"] for n in ("Mia Zz", "Leo Zz"))
        at = f"/api/profiles/{b}/phone/profile"
        self.no(400, "There's already a Mia Zz on this phone. Give this one another name, like “Mia Zz B.”.", "PUT", at, {"key": "name", "value": "mia zz"})
        self.assertEqual(DB.execute("SELECT name FROM profiles WHERE id=?", (b,)).fetchone()[0], "Leo Zz")
        self.ok("PUT", at, {"key": "name", "value": "LEO zz"})
        # (two that share one from before: each can be changed otherwise, and written another way)
        DB.execute("UPDATE profiles SET name='Mia Zz' WHERE id=?", (b,))
        self.ok("PUT", at, {"key": "sex", "value": "female"})
        self.ok("PUT", at, {"key": "name", "value": "Mia Zz"})
        self.ok("PUT", at, {"key": "name", "value": "Mia ZZ"})
        self.ok("PUT", f"/api/profiles/{a}/phone/profile", {"key": "name", "value": "Mia Quill"})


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


    def test_its_name_stays_in_no_file(self):
        name = "Quillon Ashgrove"   # fictional
        pid = profile(name, CLINIC)
        self.ok("PUT", f"/api/profiles/{pid}/phone/profile", {"key": "birthDate", "value": "1980-04-30"})
        self.ok("DELETE", f"/api/profiles/{pid}", {"confirm_name": name})
        row = DB.execute("SELECT detail FROM activity WHERE action='profile.delete' ORDER BY id DESC").fetchone()
        self.assertNotIn("name", json.loads(crypto.dec(row[0]) or "{}") if row[0] else {})
        self.assertEqual(os.path.getsize(config.DB_PATH + "-wal"), 0)
        with open(config.DB_PATH, "rb") as f:
            self.assertNotIn(name.encode(), f.read())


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

    def test_its_readme_is_for_a_phone(self):
        """Whoever gets it reads how to open it on a phone and what can be read without the app: nothing of the web app's."""
        pid = profile(NAME, CLINIC)
        said = self.opened(self.make(pid)[1])["README.txt"].decode()
        self.assertTrue(said.startswith(f"Sanguity export: {NAME}\n"))   # (what reads an export back goes by it)
        for x in ("Install Sanguity, make a person, tap Add records and choose this file.", "Without the app",
                  "There are no documents or photos in this file"):
            self.assertIn(x, said)
        for x in ("documents/ ", "journal/photos/", "insurance/", "cycle/", "watch/"):
            self.assertNotIn(x, said, "it isn't in this one")
        said, last = said.split("\nOn a Sanguity server\n")
        for x in ("python -m server.manage import PROFILE_NUMBER", "docker compose exec app"):
            self.assertIn(x, last, "a server's upload page sends whoever has it to this")
        for x in ("python", "docker", "server", "Costs", "Waiting for you", "import page", "profile", "install)", " by phone", "corrections"):
            self.assertNotIn(x, said)
        said = self.opened(self.make(rich(OTHER, "Robinia"))[1])["README.txt"].decode()
        for x in ("documents/ ", "journal/photos/ ", "insurance/ ", "watch/ "):
            self.assertIn(f"\n  {x}", said)

    def test_the_present_name_alone(self):
        """A person renamed since is named in it as now, also in the log of what was done."""
        pid = self.ok("POST", "/api/profiles", {"name": "Theobald"})["id"]
        with dbm.transaction(DB):
            journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
        for name in ("Miranda", "Mia Fairweather"):
            self.ok("PUT", f"/api/profiles/{pid}/phone/profile", {"key": "name", "value": name})
        got, path = self.make(pid)
        files = self.opened(path)
        for old in ("Theobald", "Miranda"):
            self.assertEqual([n for n, b in files.items() if old.encode() in b or old.lower() in n.lower()] + [got["name"]] * (old.lower() in got["name"]), [])
        self.assertEqual([e["detail"] for e in json.loads(files["activity.json"]) if e["action"] == "rename"], [{}, {}])
        self.assertIn("mia-fairweather", got["name"])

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
            logged = self.assertLogs("sanguity", logging.ERROR) if not isinstance(e, OSError) or e.errno == 5 else contextlib.nullcontext()
            with mock.patch.object(phone_export, "_written", side_effect=e), logged as log:   # weakened: a phone that fails as it's written
                r = inside("POST", path)
            self.assertEqual(r.status_code, 507 if getattr(e, "errno", 0) == 28 else 500)
            self.assertNotIn("Robin", r.body.decode() + str(getattr(log, "output", "")))
            self.assertEqual(left(), [])
        with mock.patch.object(phone_export, "_written", side_effect=sqlite3.DatabaseError("malformed")):   # weakened: a database that isn't one now
            self.no(409, "These records couldn't be saved in a file. A backup you saved before may still have them.", "POST", path)
        self.assertEqual(left(), [])

    def test_ten_years_with_photos_in_little_memory(self):
        pid = tl.ten_years()
        for path, in DB.execute("SELECT path FROM documents WHERE profile_id=?", (pid,)).fetchall():   # sealed, as a phone's are (made beside it, in plain)
            crypto.write_file(crypto.dec(path), crypto.read_file(crypto.dec(path)))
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
            self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: records (visits, reports and the like). "
                                          "Other things may be missing too.")
            data = json.loads(self.opened(path)["data.json"])
            self.assertTrue(380 < len(data["events"]) <= 397, len(data["events"]))   # what those pages held, and no more
            self.assertEqual((len(data["journal"]), len(data["labs"])), (1, 6))
            self.assertEqual(os.listdir(os.path.dirname(path)), [got["name"]], "nothing of the database beside it")

    def test_every_record_beside_the_damaged_pages(self):
        """Three pages of the records, a whole one between two of them: every record of the others is in the file."""
        pid = profile(NAME, of(*(ev(i, "visit", "2026-03-01T09:00:00", f"Visit {i} " + "x" * 400) for i in range(1, 401))))
        root = DB.execute("SELECT rootpage FROM sqlite_master WHERE name='events'").fetchone()[0]
        with self.copy():
            with open(config.DB_PATH, "rb") as f:
                data = f.read()
            size = int.from_bytes(data[16:18], "big")
            pages, leaves = [data[i:i + size] for i in range(0, len(data), size)], [root]
            while pages[leaves[0] - 1][0] == 5:
                leaves = [x for n in leaves for x in below(pages[n - 1])]
            with database() as db:
                kept = db.execute("SELECT id, body FROM events WHERE profile_id=? ORDER BY id", (pid,)).fetchall()
            on = {r["id"]: next(n for n in leaves if r["body"][:60].encode() in pages[n - 1]) for r in kept}
            its = list(dict.fromkeys(on.values()))
            bad = {its[len(its) // 2 - 1], its[len(its) // 2 + 1], its[-1]}
            with open(config.DB_PATH, "r+b") as f:
                for n in bad:
                    f.seek((n - 1) * size)
                    f.write(b"\xa5" * size)
            got, path = self.make(pid)
            self.assertIn("records (visits, reports and the like)", got["said"])
            whole = [json.loads(crypto.dec(r["body"]))["title"] for r in kept if on[r["id"]] not in bad]
            self.assertLess(300, len(whole))
            self.assertCountEqual([e["title"] for e in json.loads(self.opened(path)["data.json"])["events"]], whole)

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
            last = f.read(1)
            f.seek(-1, 2)
            f.write(bytes([last[0] ^ 1]))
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
            last = f.read(1)
            f.seek(-1, 2)
            f.write(bytes([last[0] ^ 1]))
        got, path = self.make(pid)
        self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: watch and phone data and 1 file.")
        self.assertEqual(len(json.loads(self.opened(path)["data.json"])["events"]), 17)

    def test_nothing_of_another_profile(self):
        pid = profile(NAME, CLINIC)
        profile(OTHER, of(ev(1, "visit", "2026-01-01", "Marchetti visit")))
        DB.execute("UPDATE events SET body='$' WHERE id=(SELECT MIN(id) FROM events WHERE profile_id=?)", (pid,))
        _, path = self.make(pid)
        self.assertNotIn(b"Marchetti", b"".join(self.opened(path).values()))


def rich(name, word):
    """A profile with something in each part an export has, each of its texts holding word."""
    c = json.loads(json.dumps(CLINIC))
    c.update(outOfPocket={"payments": [{"d": "2026-03-01", "amount": 20, "payee": f"{word} Clinic"}]}, problems=[{"name": f"{word} Anemia", "type": "Problem"}],
             upcoming=[{"t": "2026-09-01T10:00", "title": f"{word} exam"}], familyHistory=[{"relation": "Mother", "conditions": [{"name": f"{word} Asthma"}]}])
    pid = profile(name, c)
    tl.bring(pid, of(*(ev(i, "visit", f"2025-{1 + i % 12:02d}-0{1 + i % 9}T09:00:00", f"{word} {i} " + "x" * 300, "", {"type": "visit", "note": "y" * 200})
                       for i in range(1, 121)), labs=OUTSIDE["labs"]))
    ids, day = [i for i, in DB.execute("SELECT id FROM events WHERE profile_id=? ORDER BY id", (pid,))], clock.today()
    for do in (
            lambda: insurance.add(DB, pid, WHO, insurance.check({"name": f"{word} plan"})),
            lambda: costplan.save_bill(DB, pid, WHO, costplan.check_bill({"service": "2026-03-01", "provider": f"{word} clinic", "amount": 85})),
            lambda: csvmap.remember(DB, pid, WHO, ["Test", "Result", "Date"], {0: "test", 1: "value", 2: "date"}, None),
            lambda: doccat.put(DB, pid, "made-up", {"title": word}, UID),
            lambda: doccat.link(DB, pid, "made-up", {"type": "event", "key": "made-up"}, UID, False),
            lambda: doccat.make_tag(DB, pid, word, 1),
            lambda: edits.add(DB, pid, UID, "hide", ids[9]),
            lambda: edits.add(DB, pid, UID, "rename", ids[10], title=f"{word} again"),
            lambda: followups.add(DB, pid, WHO, followups.check({"text": f"{word} call"}, day)),
            lambda: labmap.remember(DB, pid, "made-up", {"listed": [{"ref": "s:0", "name": "Glukose"}], "targets": []}, {"s:0": None},
                                    {"labs": [{"name": "Glukose"}]}, WHO),
            lambda: lookmarks.write(DB, pid, WHO, "date_ok", [("event", "made-up", None)], {"title": word}),
            lambda: med_log.add(DB, pid, WHO, med_log.check(DB, pid, medications.med_key("Iron 65 mg"), "2026-03-08T09:00", "taken", today=day)),
            lambda: medications.add_own(DB, pid, WHO, {"name": f"{word} Zinc", "start": "2026-01-05"}),
            lambda: med_reminders.add(DB, pid, WHO, {"text": f"{word} made up", "med": medications.med_key("Iron 65 mg"), "from": "2026-01-01", "times": ["08:00"]}),
            lambda: crossmatch.decide(DB, pid, UID, "made-up a", "made-up b", True, []),
            lambda: unitchoices.write(DB, pid, WHO, "Glucose", None, "mg/dl", "apart", "mmol/L")):
        with dbm.transaction(DB):
            do()
    with dbm.transaction(DB):
        for i in range(40):
            entry = journal.add(DB, pid, WHO, {"kind": "note", "t": "2026-03-03T10:00", "note": f"{word} {i} " + "z" * 200})
    for n in range(2):
        kept(journal_photos._path(pid, f"made-up-{n}"), picture(n))
        DB.execute("INSERT INTO journal_photos(profile_id, entry_id, file, type, bytes, created) VALUES(?,?,?,'png',9,0)", (pid, entry, f"made-up-{n}"))
    kept(insurance._path(pid, "card-1"), picture(3))
    DB.execute("UPDATE insurance_plans SET front='card-1', front_type='png' WHERE profile_id=?", (pid,))
    page = os.path.join(prof.profile_dir(pid), "site", "visit.html")
    kept(page, f"<p>{word} page</p><img src='a.png'><img src='b.png'>".encode())
    for n, x in enumerate("ab"):
        kept(os.path.join(os.path.dirname(page), f"{x}.png"), picture(4 + n))
    DB.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?,?,?,'html')", (f"page{pid}", pid, crypto.enc(os.path.realpath(page))))
    DB.execute("UPDATE events SET detail=? WHERE id=?", (crypto.enc(json.dumps({"type": "file", "url": f"api/profiles/{pid}/documents/page{pid}"})), ids[5]))
    put(pid, labNicknames={"Hemoglobin": "Hb"}, person__sex="female")
    kept(watch_store.side_path(pid), json.dumps(WATCH).encode())
    records.forget(pid)
    return pid


def kept(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, data)


@contextlib.contextmanager
def room(more=700 << 20):
    """No more memory than this process has now and that much: a walk that never ends then fails, rather than the machine."""
    with open("/proc/self/statm", encoding="ascii") as f:
        now = int(f.read().split()[0]) * resource.getpagesize()
    was = resource.getrlimit(resource.RLIMIT_AS)
    most = min(x for x in (now + more, *was) if x != resource.RLIM_INFINITY)
    resource.setrlimit(resource.RLIMIT_AS, (most, was[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_AS, was)


def below(page):
    """The pages one of a table's inner pages leads to."""
    cells = [int.from_bytes(page[12 + 2 * i:14 + 2 * i], "big") for i in range(int.from_bytes(page[3:5], "big"))]
    return [int.from_bytes(page[c:c + 4], "big") for c in cells] + [int.from_bytes(page[8:12], "big")]


# what an export has that a damaged one may lack: each entry of data.json's lists, each file; not the counts and days in its own words
def holds(files):
    out = collections.Counter()
    for n, b in files.items():
        if n in ("README.txt", "activity.json"):
            continue
        if n != "data.json":
            out[n, b] += 1
            continue
        for k, v in json.loads(b).items():
            for part, x in (v.items() if isinstance(v, dict) else ((None, v),)):
                for y in x if isinstance(x, list) else [x]:
                    out[k, part, json.dumps(y, sort_keys=True)] += 1
    return out


class Unread(Made):
    """Whatever a damaged phone's export lacks, it says so."""
    copy = Damaged.copy

    def lacks(self, pid, whole):
        """(what the export lacks of the whole one, what it says); (None, its refusal's words) where none could be made."""
        with room():
            r = inside("POST", f"/api/profiles/{pid}/phone/export")
        if r.status_code != 200:
            self.assertEqual(r.status_code, 409, r.body)
            return None, r.json()["detail"]
        files = self.opened(os.path.join(tempfile.gettempdir(), r.json()["path"]))
        self.assertNotIn(b"Marchetti", b"".join(files.values()))
        said = r.json()["said"]
        self.assertEqual(said is not None, b"This export isn't complete." in files["README.txt"])
        if said:
            self.assertIn(said, " ".join(files["README.txt"].decode().split()))
        return whole - holds(files), said

    def whole(self, pid):
        got, path = self.make(pid)
        self.assertIsNone(got["said"])
        return holds(self.opened(path))

    def pages(self):
        with open(config.DB_PATH, "rb") as f:
            good = f.read()
        size = int.from_bytes(good[16:18], "big")
        return size, [good[i:i + size] for i in range(0, len(good), size)]

    WAYS = {   # what a page's bytes become, of (the page, another one, where its header is)
        "noise": lambda p, other, at: b"\xa5" * len(p),
        "zeros": lambda p, other, at: bytes(len(p)),
        "half": lambda p, other, at: p[:len(p) // 2] + bytes(len(p) - len(p) // 2),
        "fewer": lambda p, other, at: p[:at + 3] + (int.from_bytes(p[at + 3:at + 5], "big") // 2).to_bytes(2, "big") + p[at + 5:],
        "another": lambda p, other, at: other}

    def own(self, pid, size, pages):
        """The pages with something of the profile's, and those that lead to them."""
        whole, out = b"".join(pages), set()
        with database() as db:
            for table in {t for t, _, _ in atrest.FIELDS}:
                cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
                for c in [c for t, _, c in atrest.FIELDS if t == table and "profile_id" in cols]:
                    out |= {whole.find(v[:60].encode()) // size for v, in db.execute(f"SELECT {c} FROM {table} WHERE profile_id=? AND {c} IS NOT NULL", (pid,))}
        return sorted((out | {n for n, p in enumerate(pages) if p[0] == 5 and any(x - 1 in out for x in below(p))}) - {-1, 0})

    def cases(self, pid, seed, n):
        """n times one of the profile's pages damaged one way: the database's bytes."""
        chance, (size, pages) = random.Random(seed), self.pages()
        own = self.own(pid, size, pages)
        for i in range(n):
            at, way = chance.choice(own), list(self.WAYS)[i % len(self.WAYS)]
            bad = self.WAYS[way](pages[at], pages[chance.randrange(1, len(pages))], 0)
            yield (way, at + 1), b"".join([*pages[:at], bad, *pages[at + 1:]])

    def put(self, data):
        for end in ("-wal", "-shm"):
            with contextlib.suppress(FileNotFoundError):
                os.remove(config.DB_PATH + end)
        with open(config.DB_PATH, "wb") as f:
            f.write(data)
        records.forget()

    def test_pages_damaged_in_many_ways(self):
        pid, _ = rich(NAME, "Robinia"), rich(OTHER, "Marchetti")
        whole, lost, unsaid = self.whole(pid), 0, []
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        with self.copy():
            for n, (case, data) in enumerate(self.cases(pid, 2022, 200)):
                self.put(data)
                if n >= 100:   # and as a start leaves it, its indexes made again
                    phone.mend_indexes()
                lacks, said = self.lacks(pid, whole)
                lost += lacks is None or bool(lacks)
                if lacks and not said:
                    unsaid.append((case, len(lacks), min(k[:2] for k in lacks)))
        self.assertGreater(lost, 100, "the control: these do take records away, and it's seen")
        self.assertEqual(unsaid, [])

    def leads(self, root, pages):
        """The pages of the table or index that begins at root."""
        out, new = set(), {root}
        while new:
            out |= new
            new = {x for n in new if pages[n - 1][0] in (2, 5) for x in below(pages[n - 1])} - out
        return out

    def test_more_on_any_damaged_page(self):
        """SQLite's own error for a damaged page, whichever table's or index's, is said as damage, not as an error of the engine's."""
        pid, _ = rich(NAME, "Robinia"), rich(OTHER, "Marchetti")
        chance, bare, seen = random.Random(2022), [], collections.Counter()
        roots = DB.execute("SELECT tbl_name, rootpage FROM sqlite_master WHERE rootpage>0").fetchall()
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        with self.copy():
            size, pages = self.pages()
            of = {n: t for t, root in roots for n in self.leads(root, pages)}
            every = [n for n, t in sorted(of.items()) if any(pages[n - 1])]
            theirs = [n for n in every if of[n] in ("events", "series", "results", "imports", "journal", "edits", "settings", "documents")]
            for i in range(140):
                n, way = chance.choice(theirs if i % 2 else every), list(self.WAYS)[i // 2 % len(self.WAYS)]
                self.put(b"".join([*pages[:n - 1], self.WAYS[way](pages[n - 1], pages[chance.randrange(1, len(pages))], 0), *pages[n:]]))
                phone_more.begins()
                for path in ("phone/profile", "phone/also", "phone/changes", "phone/timeline"):
                    with room():
                        r = inside("GET", f"/api/profiles/{pid}/{path}")
                    seen[r.status_code] += 1
                    self.assertNotIn(b"Marchetti", r.body)
                    if r.status_code == 409:
                        self.assertEqual((r.json()["damaged"], set(r.json())), (True, {"detail", "damaged"}))
                    elif r.status_code != 200 and not (r.status_code == 404 and of[n] in ("meta", "memberships", "users", "profiles")):
                        bare.append((way, of[n], path, r.status_code))
        self.assertEqual(bare, [])
        self.assertGreater(seen[409], 20, "the control")

    def test_a_page_of_another_profiles_is_not_said_to_be_this_ones(self):
        pid, other = rich(NAME, "Robinia"), rich(OTHER, "Marchetti")
        whole, theirs = self.whole(pid), self.whole(other)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        with self.copy():
            size, pages = self.pages()
            alone = sorted(set(self.own(other, size, pages)) - set(self.own(pid, size, pages)))
            said = set()
            for n in [n for n in alone if pages[n][0] == 13][:12]:
                self.put(b"".join([*pages[:n], b"\xa5" * size, *pages[n + 1:]]))
                r = inside("POST", f"/api/profiles/{pid}/phone/export").json()
                files = self.opened(os.path.join(tempfile.gettempdir(), r["path"]))
                self.assertFalse(whole - holds(files))
                self.assertTrue(r["said"].startswith("Some records may be missing from the file"), r["said"])
                r = inside("POST", f"/api/profiles/{other}/phone/export").json()
                if theirs - holds(self.opened(os.path.join(tempfile.gettempdir(), r["path"]))):
                    said.add(r["said"].split(":")[0])
            self.assertEqual(said, {"Some of this couldn't be read, so it isn't in the file"})

    def test_a_page_that_leads_back_to_its_parent(self):
        pid = rich(NAME, "Robinia")
        whole = self.whole(pid)
        root = DB.execute("SELECT rootpage FROM sqlite_master WHERE name='events'").fetchone()[0]
        with self.copy():
            size, pages = self.pages()
            top, leaves = root, below(pages[root - 1])
            while pages[leaves[-1] - 1][0] == 5:
                top, leaves = leaves[-1], below(pages[leaves[-1] - 1])
            self.assertGreater(len(leaves), 6, "events has pages below its first")
            pages[leaves[-4] - 1] = pages[top - 1]
            self.put(b"".join(pages))
            began = time.monotonic()
            lacks, said = self.lacks(pid, whole)
            self.assertLess(time.monotonic() - began, 20)
            self.assertIn("records (visits, reports and the like)", said)
            self.assertTrue(lacks)
            self.assertLess(sum(n for k, n in lacks.items() if k[0] == "events"), 30, "the pages after it are read")
            for path in ("phone/profile", "phone/also", "phone/changes"):
                with room():
                    self.assertEqual(inside("GET", f"/api/profiles/{pid}/{path}").status_code, 200, path)

    def test_an_index_that_only_lacks_rows_leaves_nothing_to_say(self):
        pid = rich(NAME, "Robinia")
        for name in ("settings_key", "journal_profile"):   # one that doesn't tell whose a row is, one that does
            with self.copy(), database() as db:
                unmatched(db, name)
                self.assertIsNone(self.make(pid)[0]["said"])
                phone_more.begins()
                self.assertIs(phone.mend_indexes(), True)
                self.assertEqual((phone_more.notices(db, UID), self.make(pid)[0]["said"]), ([], None))

    def test_an_index_that_has_more_than_its_table(self):
        pid, other = rich(NAME, "Robinia"), rich(OTHER, "Marchetti")
        whole = self.whole(pid)
        with self.copy():
            with database() as db:   # a row gone from the table alone, as when its page has lost it
                away = db.execute("SELECT type, name, tbl_name, rootpage, sql FROM sqlite_master WHERE type='index' AND tbl_name='journal'").fetchall()
                db.execute("PRAGMA writable_schema=ON")
                db.execute("DELETE FROM sqlite_master WHERE type='index' AND tbl_name='journal'")
                db.execute("PRAGMA writable_schema=RESET")
                db.execute("DELETE FROM journal WHERE id=(SELECT MIN(id) FROM journal WHERE profile_id=?)", (pid,))
                db.execute("PRAGMA writable_schema=ON")
                db.executemany("INSERT INTO sqlite_master VALUES(?,?,?,?,?)", [tuple(r) for r in away])
                db.execute("PRAGMA writable_schema=RESET")
            words = "Some of this couldn't be read, so it isn't in the file: journal entries."
            lacks, said = self.lacks(pid, whole)
            self.assertEqual((sum(lacks.values()), said), (1, words))
            for opening in range(3):   # the first makes the indexes again, and then only what it noted tells
                phone_more.begins()
                self.assertIs(phone.mend_indexes(), True)
                self.assertIs(phone.may_clear(), False, "the loss is noted, at each later opening too")
                with database() as db:
                    phone_damage.opened(db)
                    self.assertEqual([x["id"] for x in phone_more.notices(db, UID)], ["damaged"])
                    self.assertEqual(phone._wrong_indexes(db), set())
                lacks, said = self.lacks(pid, whole)
                self.assertEqual((sum(lacks.values()), said), (1, words))
                self.assertIsNone(inside("POST", f"/api/profiles/{other}/phone/export").json()["said"], "another's isn't")

    def test_every_sealed_field(self):
        pid = rich(NAME, "Robinia")
        whole, tried, unsaid = self.whole(pid), set(), []
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        for table, key, col in atrest.FIELDS:
            if "profile_id" not in [r[1] for r in DB.execute(f"PRAGMA table_info({table})")]:
                continue
            r = DB.execute(f"SELECT {key}, {col} FROM {table} WHERE profile_id=? AND {col} IS NOT NULL ORDER BY {key} DESC", (pid,)).fetchone()
            if not r:
                continue
            tried.add(table)
            for bad in (r[1][:-8] + "AAAAAAA=", r[1][len(crypto.FIELD):], "$", ""):
                DB.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?", (bad, r[0]))
                records.forget(pid)
                lacks, said = self.lacks(pid, whole)
                if lacks and not said:
                    unsaid.append((table, col, bad[:6]))
            DB.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?", (r[1], r[0]))
        self.assertEqual(unsaid, [])
        self.assertLessEqual({"labmaps", "doc_links", "look_marks", "csv_maps", "unit_choices", "events", "journal", "doc_catalog"}, tried)
        records.forget(pid)
        self.assertEqual(self.lacks(pid, whole), (collections.Counter(), None))

    def test_the_words_for_what_is_left_out_quietly(self):
        pid = rich(NAME, "Robinia")
        for table, col, said in (("labmaps", "source", "lab names you matched"), ("doc_links", "body", "links between documents and records"),
                                 ("look_marks", "value", "answers you gave"), ("csv_maps", "mapping", "spreadsheet columns you matched"),
                                 ("unit_choices", "value", "units you chose")):
            was = DB.execute(f"SELECT id, {col} FROM {table} WHERE profile_id=?", (pid,)).fetchone()
            DB.execute(f"UPDATE {table} SET {col}='$' WHERE id=?", (was[0],))
            self.assertEqual(self.make(pid)[0]["said"], f"Some of this couldn't be read, so it isn't in the file: {said}.")
            DB.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (was[1], was[0]))

    def test_files_cut_short_or_with_a_damaged_beginning(self):
        pid = rich(NAME, "Robinia")
        site = os.path.join(prof.profile_dir(pid), "site")
        for path, name in ((journal_photos._path(pid, "made-up-1"), "journal/photos/"), (insurance._path(pid, "card-1"), "insurance/"),
                           (os.path.join(site, "visit.html"), "visit.html"), (os.path.join(site, "a.png"), "a.png"), (watch_store.side_path(pid), "watch/daily.json")):
            with open(path, "rb") as f:
                good = f.read()
            for bad in (b"", bytes(16) + good[16:], good[:-1] + bytes([good[-1] ^ 1]), good[:len(good) // 2], None):
                if bad is None:
                    os.remove(path)
                else:
                    with open(path, "wb") as f:
                        f.write(bad)
                if bad is None and not name.startswith(("journal", "insurance", "visit")):
                    continue   # (nothing tells that a picture or a summary was there)
                got, made = self.make(pid)
                files = self.opened(made)
                self.assertEqual(got["said"], "Some of this couldn't be read, so it isn't in the file: "
                                 + ("watch and phone data." if name.startswith("watch") else "1 file."), (name, bad and bad[:4]))
                self.assertNotIn(bad, [b for n, b in files.items() if name in n])
                self.assertEqual(any(n.endswith("visit.html") for n in files), name != "visit.html", "the page stays without its picture")
                self.assertEqual(any(n.endswith("b.png") for n in files), name != "visit.html")
            with open(path, "wb") as f:
                f.write(good)
        self.assertIsNone(self.make(pid)[0]["said"])

    def test_a_start_seals_nothing_that_was_damaged(self):   # which would make it one that opens
        pid = rich(NAME, "Robinia")
        photo = journal_photos._path(pid, "made-up-1")
        with open(photo, "r+b") as f:
            f.write(bytes(16))
        empty = insurance._path(pid, "card-1")
        os.truncate(empty, 0)
        i = DB.execute("SELECT MIN(id) FROM events WHERE profile_id=?", (pid,)).fetchone()[0]
        DB.execute("UPDATE events SET body='$' WHERE id=?", (i,))
        dbm.meta_set(DB, atrest.SEALED_META, str(len(dbm.SCHEMA)))   # as after any start
        self.assertEqual(atrest.seal_everything(DB), {"files": 0, "fields": 0})
        self.assertEqual(self.make(pid)[0]["said"], "Some of this couldn't be read, so it isn't in the file: "
                                                    "records (visits, reports and the like), and 2 files.")
        with mock.patch.object(config, "PHONE", False):   # weakened: a server seals what's there in plain, as it did
            self.assertEqual(atrest.seal_everything(DB), {"files": 2, "fields": 1})

    def test_a_damaged_field_or_file_doesnt_stop_the_start(self):   # which would close everything
        dbm.meta_set(DB, atrest.SEALED_META, str(len(dbm.SCHEMA)))
        pid = rich(NAME, "Robinia")
        i, body = DB.execute("SELECT id, body FROM events WHERE profile_id=? ORDER BY id LIMIT 1", (pid,)).fetchone()
        for path, head in ((journal_photos._path(pid, "made-up-1"), b"SGE1"), (insurance._path(pid, "card-1"), b"SGS1")):
            with open(path, "r+b") as f:
                f.write(head + bytes(4))   # another key's, by its number
        for bad in (body[:-3], crypto.FIELD + "AAAA" + body[len(crypto.FIELD) + 4:], crypto.FIELD):
            DB.execute("UPDATE events SET body=? WHERE id=?", (bad, i))
            self.assertEqual(atrest.seal_everything(DB), {"files": 0, "fields": 0})
            self.assertEqual(DB.execute("SELECT body FROM events WHERE id=?", (i,)).fetchone()[0], bad)
        records.forget(pid)
        self.assertEqual(self.make(pid)[0]["said"], "Some of this couldn't be read, so it isn't in the file: "
                                                    "records (visits, reports and the like), and 2 files.")


class WaysOut(Made):
    """One record that doesn't open closes no way out."""
    SAID = f"Some of {NAME}'s records can't be read, so they can't be shown. Save what can be read, or bring back a backup."
    UNREAD = "Some of this couldn't be read, so it may not all be here."

    def spoil(self, table, col, pid):
        r = DB.execute(f"SELECT id, {col} FROM {table} WHERE profile_id=? AND {col} IS NOT NULL ORDER BY id LIMIT 1", (pid,)).fetchone()
        DB.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (r[1][:-8] + "AAAAAAA=", r[0]))
        records.forget(pid)
        return lambda: (DB.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (r[1], r[0])), records.forget(pid))

    def test_whichever_record_it_is(self):
        pid, other = rich(NAME, "Robinia"), profile(OTHER, CLINIC)
        shown = [f"/api/profiles/{pid}/phone/{x}" for x in ("timeline", "labs", "medications")]
        shown = [p for p in shown if inside("GET", p).status_code == 200]
        self.assertGreaterEqual(len(shown), 2)
        self.assertEqual(self.ok("GET", f"/api/profiles/{pid}/phone/profile")["unread"], None)
        refused = 0
        for table, col in (("events", "body"), ("events", "detail"), ("series", "body"), ("results", "body"), ("settings", "sealed"), ("edits", "value"), ("imports", "meta"),
                           ("journal", "body"), ("med_reminders", "body"), ("same_results", "value"), ("documents", "path")):
            phone_more.begins()
            mend = self.spoil(table, col, pid)
            with self.subTest(table):
                got = self.ok("GET", f"/api/profiles/{pid}/phone/profile")
                self.assertEqual((got["fields"][0]["value"], got["export"]["said"]), (NAME, "Anyone with this file can read these records."))
                self.assertIn(f"This removes everything in “{NAME}” from this phone", got["removing"]["said"])
                self.assertEqual(got["removing"]["backup"], "No backup has been saved.")
                also = self.ok("GET", f"/api/profiles/{pid}/phone/also")
                self.assertGreater(len(also["kinds"]), 5)
                changes = self.ok("GET", f"/api/profiles/{pid}/phone/changes")
                self.assertGreaterEqual(len(changes["rows"]), 1)
                if table in ("edits", "journal"):
                    self.assertIn(self.UNREAD, [got["unread"], also["unread"], changes["unread"]])
                if table == "settings":
                    self.assertNotIn("Not set", [f["said"] for f in got["fields"] if f["key"] == "sex"], "it isn't said to be unset")
                for path in shown:
                    r = inside("GET", path)
                    if r.status_code != 200:
                        refused += 1
                        self.assertEqual((r.status_code, r.json()), (409, {"detail": self.SAID, "damaged": True}), path)
                        self.assertEqual({k.lower(): v for k, v in dict(r.headers).items()}["cache-control"], "no-store")
                        self.assertEqual([x["id"] for x in phone_more.notices(DB, UID)], ["damaged"])
                self.assertIsNotNone(self.make(pid)[0]["said"])
                self.assertEqual(inside("GET", f"/api/profiles/{other}/phone/timeline").status_code, 200)
            mend()
        self.assertGreater(refused, 5)
        self.assertEqual([x["id"] for x in phone_more.notices(DB, UID)], [], "gone once it's put right")
        self.assertEqual([self.ok("GET", f"/api/profiles/{pid}/phone/{x}")["unread"] for x in ("profile", "also", "changes")], [None] * 3)
        self.spoil("events", "body", pid)
        self.ok("DELETE", f"/api/profiles/{pid}", {"confirm_name": NAME})

    def test_another_error_is_still_one_and_nothing_is_logged_but_the_kind(self):
        pid = profile(NAME, CLINIC)
        path = f"/api/profiles/{pid}/phone/timeline"
        with mock.patch.object(pt, "_ready", side_effect=RuntimeError("Robin")):   # weakened: a bug of the engine's
            self.assertEqual(inside("GET", path).status_code, 500)
            self.spoil("events", "body", pid)
            with self.assertLogs("sanguity", logging.ERROR) as log:
                self.assertEqual(inside("GET", path).status_code, 409)
        self.assertEqual([x.getMessage() for x in log.records], ["GET /api/profiles/{pid}/phone/timeline: a profile's records can't all be read: RuntimeError"])
        self.assertIsNone(log.records[0].exc_info)
        with mock.patch.object(config, "PHONE", False):   # weakened: a server's answer to it stays what it was
            self.assertIsNone(asked_of_a_server(pid))


    def test_a_full_phone_or_one_thats_busy_isnt_damage(self):
        pid = profile(NAME, CLINIC)
        self.spoil("events", "body", pid)
        busy, full = sqlite3.OperationalError("database is locked"), sqlite3.OperationalError("database or disk is full")
        busy.sqlite_errorcode, full.sqlite_errorcode, full.sqlite_errorname = sqlite3.SQLITE_BUSY, sqlite3.SQLITE_FULL, "SQLITE_FULL"
        for e in (busy, full, OSError(28, "No space left on device"), MemoryError()):
            for on, path in ((pt, "timeline"), (phone_more, "profile"), (phone_more, "also"), (phone_more, "changes")):
                name = {"timeline": "_ready", "profile": "_fields", "also": "_also", "changes": "_changes"}[path]
                with mock.patch.object(on, name, side_effect=e):   # weakened: a phone in that state as it's asked
                    r = inside("GET", f"/api/profiles/{pid}/phone/{path}")
                    self.assertEqual(r.status_code, 503 if e is busy else 500 if isinstance(e, MemoryError) else 507, (e, path))   # (main.read_only_database's, full_phone's)
                    self.assertNotIn(b'"damaged"', r.body)

    def test_what_was_saved_is_answered_as_saved(self):
        pid = rich(NAME, "Robinia")
        for table, col in (("events", "body"), ("series", "body"), ("edits", "value"), ("imports", "meta")):
            mend = self.spoil(table, col, pid)
            for key, value in (("sex", "male"), ("birthDate", "1980-04-30"), ("units.lab", "si"), ("name", "Robin F."), ("sex", ""), ("birthDate", ""),
                               ("birthDate", ""), ("units.lab", "reported"), ("units.lab", "reported"), ("name", NAME)):
                got = self.ok("PUT", f"/api/profiles/{pid}/phone/profile", {"key": key, "value": value})
                self.assertEqual({f["key"]: f["value"] for f in got["fields"]}[key], value, (table, key))
                self.assertEqual(set(got), {"fields", "removing", "export", "unread"})
            self.assertEqual(inside("PUT", f"/api/profiles/{pid}/phone/profile", {"key": "birthDate", "value": "1980"}).status_code, 400)
            mend()


class Starts(Made):
    """What a start does with a phone's data, in a process of its own."""
    def folder(self):
        """A copy of the data folder as a stop would leave it."""
        to = tempfile.mkdtemp(dir=TMP, prefix="phone-")
        self.addCleanup(shutil.rmtree, to, True)
        for n in os.listdir(TMP):
            if n.startswith(("sanguity.db", "before-update")) or n == "profiles":
                (shutil.copytree if n == "profiles" else shutil.copy)(os.path.join(TMP, n), os.path.join(to, n))
        return to

    def named(self, folder, name):
        """The files with name in them or in their own, but for the temporary folder's."""
        out = []
        for at, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d != "tmp" and not d.startswith("phone-")]
            for n in files:
                with open(os.path.join(at, n), "rb") as f:
                    if name.encode() in f.read() or name in n:
                        out.append(n)
        return out

    def test_a_removed_profiles_name_is_in_no_file(self):
        name, before = "Quillon Ashgrove", os.path.join(config.DATA_DIR, "before-update.db")   # fictional
        for reading in (False, True):
            pid = profile(name, CLINIC)
            DB.execute("VACUUM INTO ?", (before,))
            self.addCleanup(lambda: os.path.exists(before) and os.remove(before))
            self.assertIn("before-update.db", self.named(config.DATA_DIR, name))
            with database() as reader:
                if reading:
                    reader.execute("BEGIN")
                    reader.execute("SELECT COUNT(*) FROM profiles").fetchone()
                self.ok("DELETE", f"/api/profiles/{pid}", {"confirm_name": name})
            self.assertFalse(os.path.exists(before))
            after = self.folder()
            if not reading:
                self.assertEqual(self.named(config.DATA_DIR, name), [])
            else:
                self.assertIn("sanguity.db-wal", self.named(after, name), "the control: a reader held it")
            self.assertIsNone(start(after, keys=(KEY,))["stopped"])
            self.assertEqual(self.named(after, name), [])

    def test_the_start_after_an_update_seals_what_it_added(self):
        pid = profile(NAME, CLINIC)
        with dbm.transaction(DB):
            followups.add(DB, pid, WHO, followups.check({"text": "made up"}, clock.today()))
        after = self.folder()
        self.assertIsNone(start(after, keys=(KEY,))["stopped"])   # this version's own: nothing is in plain
        update = ("from server import atrest; dbm.SCHEMA = [*dbm.SCHEMA, \"ALTER TABLE followups ADD COLUMN made_up TEXT; UPDATE followups SET made_up='plain'\"]; "
                  "atrest.FIELDS += (('followups', 'id', 'made_up'),)")

        def there():
            with contextlib.closing(sqlite3.connect(os.path.join(after, "sanguity.db"))) as db:
                return db.execute("SELECT made_up FROM followups").fetchone()[0]
        self.assertIsNone(start(after, keys=(KEY,), first=update)["stopped"])
        self.assertEqual(crypto.dec(there()), "plain")
        self.assertTrue(there().startswith(crypto.FIELD))
        with contextlib.closing(sqlite3.connect(os.path.join(after, "sanguity.db"), isolation_level=None)) as db:
            db.execute("UPDATE followups SET made_up='damaged'")
        self.assertIsNone(start(after, keys=(KEY,), first=update)["stopped"])
        self.assertEqual(there(), "damaged", "any other start leaves it")


def asked_of_a_server(pid):
    """What main.guard's look says of an error on a profile with a record that doesn't open, outside phone mode."""
    from server import phone_damage
    return phone_damage.answer({"path_params": {"pid": str(pid)}}, "GET", KeyError("Robin"))


TAKEN = of(ev(1, "med", "2026-01-05", "Vitamin D", "", {"type": "med"}))


class Notices(Case):
    ZONE = "Your phone is on another time zone now. Doses stay at the same clock times."

    def said(self):
        return [(x["id"], x["said"]) for x in phone_more.notices(DB, UID)]

    def there(self, zone):
        os.environ["TZ"] = zone
        time.tzset()
        phone_more.begins()

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda tz: (os.environ.pop("TZ", None) if tz is None else os.environ.__setitem__("TZ", tz), time.tzset()), os.environ.get("TZ"))
        DB.execute("DELETE FROM meta WHERE k=?", (phone_more.ZONE_META,))

    def test_damaged(self):
        for sound, said in ((True, []), (None, []), (False, [("damaged", phone.TOLD_SAID)])):   # (None: it couldn't be checked)
            with mock.patch.multiple(phone, _sound=sound, _asked=time.monotonic()):   # weakened: what the start's check found
                self.assertEqual(self.said(), said)
                self.assertEqual(self.ok("GET", "/api/me")["damaged"], said[0][1] if said else None, "the same words")

    def test_a_setting_that_cant_be_read_is_said_once_and_can_be_set_again(self):
        pid = rich(NAME, "Robinia")
        for bad in ("$", crypto.enc("7")):   # one that doesn't open, one that isn't what it was
            DB.execute("UPDATE settings SET sealed=? WHERE profile_id=? AND key='person.sex'", (bad, pid))
            words = settings.LOST_SAID[0].format(f"the sex used for ranges ({NAME})")
            self.assertEqual(self.said(), [("settings", words)])
            self.assertEqual(self.ok("GET", "/api/me")["damaged"], words)
            got = self.ok("GET", f"/api/profiles/{pid}/phone/profile")
            self.assertEqual({f["key"]: f["said"] for f in got["fields"]}["sex"], "Damaged. Set it again.")
            self.assertEqual(got["unread"], WaysOut.UNREAD)
            self.assertIsNone(self.ok("GET", f"/api/profiles/{pid}/phone/also")["unread"], "nothing it counts")
            self.assertIn("settings", self.ok("POST", f"/api/profiles/{pid}/phone/export")["said"])
            got = self.ok("PUT", f"/api/profiles/{pid}/phone/profile", {"key": "sex", "value": "female"})
            self.assertEqual(({f["key"]: f["said"] for f in got["fields"]}["sex"], got["unread"], self.said()), ("Female", None, []))

    def test_a_schedule_line_that_cant_be_read_is_said_on_medications_alone(self):
        pid = rich(NAME, "Robinia")
        for bad in ("$", crypto.enc(json.dumps({"med": "made-up", "times": 7}))):
            DB.execute("UPDATE med_reminders SET body=? WHERE profile_id=?", (bad, pid))
            records.forget(pid)
            self.assertIn("One line", self.ok("GET", f"/api/profiles/{pid}/phone/medications")["damaged"]["said"])
            self.assertEqual([self.ok("GET", f"/api/profiles/{pid}/phone/{x}")["unread"] for x in ("profile", "also", "changes")], [None] * 3)
            self.assertEqual((self.said(), self.ok("GET", "/api/me")["damaged"]), ([], None))
            self.assertEqual(self.ok("POST", f"/api/profiles/{pid}/phone/export")["said"],
                             "Some of this couldn't be read, so it isn't in the file: medication reminders.")

    def test_the_start_says_whether_its_damaged(self):
        with open(os.path.join(os.path.dirname(phone_more.__file__), "main.py"), encoding="utf-8") as f:
            start = f.read()
        self.assertLess(start.index("phone_more.begins()"), start.index("phone.mend_indexes()"))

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

    def test_a_dose_logged_elsewhere_of_late(self):
        """A second sentence, in a field of its own: for a dose of the last day, or of the last week for one not taken every day."""
        more = "Doses you logged before count for the nearest time here, so check Today. Before a long trip, ask your doctor or pharmacist how to move your times."
        key = medications.med_key("Vitamin D")
        for days, ago, want in ((list(med_reminders.DAYS), 20, more), (list(med_reminders.DAYS), 30, None), (["mo"], 6 * 24, more), (["mo"], 8 * 24, None)):
            for tz in ("America/New_York", ""):
                with self.subTest(days=days, ago=ago, tz=tz):
                    self.setUp()
                    put(dates__timeZone="")   # as on a phone: its own clock
                    self.there("America/New_York")
                    pid = profile(NAME, TAKEN)
                    self.schedule(pid, days=days)
                    self.said()
                    t = datetime.datetime.fromtimestamp(clock.time() - ago * 3600).strftime("%Y-%m-%dT%H:%M")
                    with dbm.transaction(DB):
                        med_log.add(DB, pid, WHO, {"med": key, "name": "Vitamin D", "t": t, "status": "taken", "note": "", "slot": "08:00", "tz": tz})
                    self.there("Asia/Tokyo")
                    self.assertEqual(phone_more.notices(DB, UID), [{"id": "zone", "said": self.ZONE, **({"doses_said": want} if want and tz else {})}])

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
        phone_more.begins()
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
