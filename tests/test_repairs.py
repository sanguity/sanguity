#!/usr/bin/env python3
"""The start-up repairs can finish: a record nobody can read is left as it is and counted (<module>.repair_state), the
rest are repaired, and records are merged only where they would be with every record read. Fictional data only.

  python3 tests/test_repairs.py
"""
import base64, contextlib, errno, io, itertools, json, os, random, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-repairs-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, appeals, atrest, config, crypto, cycle_tracking, db as dbm, edits, export, history, labmap, main,   # noqa: E402
                    medications, milestones, oop, profiles as prof, records, settings, sync, uploads, watch_keys)
from server.importers import common   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
DAMAGED = "not what the app encrypts"


def quiet(fn, *a):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a)


def start():
    """A whole start of the app, its log."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):   # (the lifespan's: every repair in its order)
        with TestClient(main.app, base_url="http://testserver"):
            pass
    return out.getvalue()


def rows(db):
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    return {n: sorted(repr(tuple(r)) for r in db.execute(f'SELECT * FROM "{n}"')
                      if not (n == "meta" and r[0] == "setup_code"))   # (no accounts here: a new code each start)
            for n in names}


class Repairs(unittest.TestCase):
    serial = itertools.count(10)   # (a key of its own for each record that is no copy)

    @classmethod
    def setUpClass(cls):
        start()

    def setUp(self):
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        for table in ("profiles", "activity"):
            self.db.execute(f"DELETE FROM {table}")
        for mark in (records.STAMPED_KEYS, records.COPIES, "fhir_stamped_moves", "milestones_waiting", medications.OLD_KEYS, edits.MIGRATED, milestones.MIGRATED,
                     cycle_tracking.STRIPPED, cycle_tracking.REFUSALS, "cycle_owed_unread", "cycle_refused_unread", "cycle_restored_unread"):
            dbm.meta_set(self.db, mark, None)
        with contextlib.suppress(ImportError):
            from server import repairs
            repairs.forget()
        self.pid = prof.create_profile(self.db, "Ada (fictional)")
        with dbm.transaction(self.db):
            self.conn = self.db.execute("""INSERT INTO connections(profile_id, source, issuer, fhir_base, state, created)
                VALUES(?, 'Fictional', 'https://a.example/fhir', 'https://a.example/fhir', 'active', 0)""",
                                        (self.pid,)).lastrowid

    def pulled(self, key, title, **data):
        """One pull's import of one visit, keyed key: (import id, event id)."""
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, {"events": [{"id": 1, "t": "2025-03-04T09:00:00", "k": "visit",
                                                              "title": title, "key": key}], **data}, "upload")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
        return iid, self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()[0]

    def copy(self, n, title=None):
        return self.pulled(f"fhir:#req-{n}|Encounter/1", title or f"Visit {n}")

    def damage(self, eid):
        was = self.db.execute("SELECT body FROM events WHERE id=?", (eid,)).fetchone()[0]
        self.db.execute("UPDATE events SET body=? WHERE id=?", (DAMAGED, eid))
        return was

    def mend(self, eid, body):
        self.db.execute("UPDATE events SET body=? WHERE id=?", (body, eid))

    def mark(self):
        dbm.meta_set(self.db, records.STAMPED_KEYS, "1")
        dbm.meta_set(self.db, records.COPIES, "1")

    def repair(self):
        quiet(records.rekey_stamped, self.db)
        return quiet(records.merge_copies, self.db)

    def visits(self):
        return {r["id"]: records._dec(r["body"])["title"] for r in
                self.db.execute("SELECT id, body FROM events WHERE profile_id=? ORDER BY id", (self.pid,))
                if r["body"] != DAMAGED}

    def history(self, eid):
        return [(r["import_id"], records._dec(r["previous"])["body"]["title"]) for r in
                self.db.execute("SELECT import_id, previous FROM sync_changes WHERE event_id=? ORDER BY id", (eid,))]

    def row(self, eid):
        return tuple(self.db.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone())

    # ---------------------------------------------------------------- records

    def test_one_unreadable_event_lets_the_rest_be_merged(self):
        _, a = self.copy(1)
        _, b = self.copy(2)
        _, c = self.pulled("fhir:#req-3|Encounter/9", "Another")
        self.damage(c)
        self.mark()
        before = self.row(c)
        self.assertEqual(records.repair_state(self.db), {"owed": True, "left": 0})
        self.repair()
        self.assertEqual(self.visits(), {a: "Visit 2"})
        self.assertEqual(self.row(c), before)
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertTrue(dbm.meta_get(self.db, records.STAMPED_KEYS))
        self.assertTrue(dbm.meta_get(self.db, records.COPIES))

    def test_left_record_readable_again_is_repaired(self):
        one, a = self.copy(1)
        two, _ = self.copy(2)
        three, c = self.copy(3)
        body = self.damage(c)
        self.mark()
        self.repair()
        self.assertEqual(self.visits(), {a: "Visit 2"})
        self.mend(c, body)
        self.repair()
        self.assertEqual(self.visits(), {a: "Visit 3"})
        self.assertEqual(self.history(a), [(two, "Visit 1"), (three, "Visit 2")], "as if all were read at once")
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})
        self.assertIsNone(dbm.meta_get(self.db, records.STAMPED_KEYS))
        self.assertIsNone(dbm.meta_get(self.db, records.COPIES))

    def test_an_unreadable_earlier_copy_readable_again_keeps_the_latest_words(self):
        one, a = self.copy(1)
        two, b = self.copy(2)
        three, _ = self.copy(3)
        body = self.damage(a)
        self.mark()
        self.repair()
        self.assertEqual(self.visits(), {b: "Visit 3"})
        self.mend(a, body)
        self.repair()
        self.assertEqual(self.visits(), {a: "Visit 3"})
        self.assertEqual(self.history(a), [(two, "Visit 1"), (three, "Visit 2")])

    def test_an_unreadable_row_between_copies_keeps_them_apart_until_it_is_read(self):
        """Merged without it, its older words would later be taken for the latest."""
        one, a = self.copy(1)
        two, b = self.copy(2)
        three, c = self.copy(3)
        body = self.damage(b)
        self.mark()
        self.repair()
        self.assertEqual(self.visits(), {a: "Visit 1", c: "Visit 3"})
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.mend(b, body)
        self.repair()
        self.assertEqual(self.visits(), {a: "Visit 3"})
        self.assertEqual(self.history(a), [(two, "Visit 1"), (three, "Visit 2")])

    def test_a_later_pulls_change_of_an_earlier_copy_is_never_written_over(self):
        _, a = self.pulled("fhir:Encounter/1", "Visit 1")
        _, b = self.pulled("fhir:Encounter/1", "Visit 2")
        third, _ = self.pulled("fhir:Encounter/2", "Unrelated")
        self.update(third, a, "Visit 1 changed since")
        dbm.meta_set(self.db, records.COPIES, "1")
        quiet(records.merge_copies, self.db)
        self.assertEqual(set(self.visits()) & {a, b}, {a, b})
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertTrue(dbm.meta_get(self.db, records.COPIES))

    def test_an_unreadable_imports_lists_between_copies_keep_the_entries_apart(self):
        entry = lambda name: {"problems": [{"name": name, "key": "fhir:Condition/1"}]}
        ids = [self.pulled(f"fhir:Encounter/{n}", "V", **entry(f"Problem {n}"))[0] for n in (1, 2, 3)]
        was = self.db.execute("SELECT meta FROM imports WHERE id=?", (ids[1],)).fetchone()[0]
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (DAMAGED, ids[1]))
        dbm.meta_set(self.db, records.COPIES, "1")
        names = lambda: [x["name"] for r in self.db.execute("SELECT meta FROM imports WHERE profile_id=? AND meta<>?", (self.pid, DAMAGED))
                         for x in records._dec(r["meta"])["problems"]]
        quiet(records.merge_copies, self.db)
        self.assertEqual(names(), ["Problem 1", "Problem 3"])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (was, ids[1]))
        quiet(records.merge_copies, self.db)
        self.assertEqual(names(), ["Problem 3"])

    def test_unreadable_lab_rows_are_left_and_nothing_stops(self):
        iid, eid = self.pulled("fhir:Encounter/1", "Visit", labs=[{"name": "Glucose", "unit": "mg/dL",
                                                                  "pts": [["2025-03-04T09:00:00", 90]]}])
        with dbm.transaction(self.db):
            item = self.db.execute("INSERT INTO events(profile_id, import_id, body, detail) VALUES(?, ?, ?, ?)",
                                   (self.pid, iid, records._enc({"k": "labitem", "t": "2025-03-04T09:00:00"}),
                                    records._enc({"rows": [["Glucose", "90"]], "keys": ["fhir:Observation/1"]}))).lastrowid
        self.db.execute("UPDATE results SET body=? WHERE import_id=?", (DAMAGED, iid))
        dbm.meta_set(self.db, records.COPIES, "1")
        quiet(records.merge_copies, self.db)
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertTrue(self.row(item))
        self.assertTrue(dbm.meta_get(self.db, records.COPIES))

    # ---------------------------------------------------------------- the other repairs

    def test_failing_profile_is_left_not_owed(self):
        _, a = self.pulled("fhir:Encounter/1", "Visit")
        self.db.execute("INSERT INTO med_reminders(profile_id, body, created, created_name) VALUES(?, ?, 0, ?)",
                        (self.pid, records._enc({"med": "vitamin b"}), crypto.enc("Ada")))
        self.damage(a)
        self.assertEqual(medications.repair_state(self.db), {"owed": True, "left": 0})
        self.assertEqual(quiet(medications.rekey_old, self.db), 0)
        self.assertEqual(medications.repair_state(self.db), {"owed": False, "left": 1})
        self.assertIsNone(dbm.meta_get(self.db, medications.OLD_KEYS))

    def test_nothing_to_move_is_done(self):
        self.db.execute("DELETE FROM profiles")
        for module, repair in ((edits, edits.migrate_corrections), (milestones, milestones.migrate)):
            quiet(repair, self.db)
            self.assertEqual(module.repair_state(self.db), {"owed": False, "left": 0}, module.__name__)

    def test_plain_file_that_cant_be_read_is_left(self):
        os.makedirs(prof.profile_dir(self.pid), exist_ok=True)
        data, conf = prof.data_path(self.pid), os.path.join(prof.profile_dir(self.pid), "settings.json")
        for path in (data, conf):
            crypto.write_file(path, b"{ not json")
        self.assertEqual(prof.repair_state(self.db), {"owed": True, "left": 0})
        self.assertEqual(settings.repair_state(self.db), {"owed": True, "left": 0})
        for _ in range(2):
            quiet(prof.migrate_files, self.db)
            quiet(settings.migrate_files, self.db, prof.profile_dir)
            for path in (data, conf):
                self.assertEqual(crypto.read_file(path), b"{ not json", path)
            self.assertEqual(prof.repair_state(self.db), {"owed": False, "left": 1})
            self.assertEqual(settings.repair_state(self.db), {"owed": False, "left": 1})
            self.pulled("fhir:Encounter/1", "Imported since")   # an import since doesn't say the file was loaded

    def upload(self):
        body = b'<?xml version="1.0"?>\n<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n</HealthData>\n'
        up = uploads.create(self.db, self.pid, None)
        uploads.add_file(self.db, self.pid, up, "apple_health_export/export.xml", io.BytesIO(body))
        uploads.finish(self.db, self.pid, up, unzip=False)
        return up, next(p for u, rel, p in uploads.stored_files(self.db, self.pid) if u == up)

    def test_an_upload_that_cant_be_read_holds_up_no_other(self):
        (bad, lost), (good, kept), (odd, _) = self.upload(), self.upload(), self.upload()
        os.remove(lost)
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (DAMAGED.join(("enc:", "")), odd))
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": True, "left": 0})
        self.assertEqual(quiet(cycle_tracking.strip_old, self.db), 1)
        self.assertNotIn(b"SexualActivity", crypto.read_file(kept))
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 2})
        before = rows(self.db)
        self.assertEqual(quiet(cycle_tracking.strip_old, self.db), 0)
        self.assertEqual(rows(self.db), before)
        with open(lost, "wb"):
            pass
        crypto.write_file(lost, b'<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n</HealthData>\n')
        self.assertEqual(quiet(cycle_tracking.strip_old, self.db), 1, "tried again at every start")
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 1})

    # ---------------------------------------------------------------- what pulls since changed

    def pull_import(self):
        """A later pull's own import, holding nothing."""
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, {"events": []}, "sync")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
        return iid

    def update(self, iid, eid, title):
        """A pull's change of one copy alone, as sync_changes keeps it."""
        r = self.db.execute("SELECT body FROM events WHERE id=?", (eid,)).fetchone()
        was = records._dec(r["body"])
        self.db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                        (iid, eid, records._enc({"body": was, "detail": None, "cost": None})))
        self.db.execute("UPDATE events SET body=? WHERE id=?", (records._enc({**was, "title": title}), eid))

    def pull_again(self, key, title):
        """A real pull's update in place of every event keyed key: its import's id."""
        iid = self.pull_import()
        e = {"id": "v", "t": "2025-03-04T09:00:00", "k": "visit", "title": title, "key": key}
        with dbm.transaction(self.db):
            sync._update_in_place(self.db, self.pid, iid, [e], {}, {}, cid=self.conn, base="https://a.example/fhir")
        return iid

    def two_copies(self):
        _, a = self.pulled("fhir:Encounter/1", "Visit 1")
        _, b = self.pulled("fhir:Encounter/1", "Visit 2")
        dbm.meta_set(self.db, records.COPIES, "1")
        return a, b

    def assert_merged(self, a, title):
        self.assertEqual(self.visits(), {a: title})
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})
        self.assertIsNone(dbm.meta_get(self.db, records.COPIES))

    def test_copies_a_pull_since_updated_alike_are_merged(self):
        a, _ = self.two_copies()
        self.pull_again("fhir:Encounter/1", "Visit 4")
        quiet(records.merge_copies, self.db)
        self.assert_merged(a, "Visit 4")

    def test_a_pull_that_brought_the_earlier_copy_up_to_the_latest_holds_up_nothing(self):
        a, _ = self.two_copies()
        self.pull_again("fhir:Encounter/1", "Visit 2")
        quiet(records.merge_copies, self.db)
        self.assert_merged(a, "Visit 2")

    def entries(self):
        key = "fhir:Condition/1"
        ids = [self.pulled(f"fhir:Encounter/{n}", "V", problems=[{"name": f"Problem {n}", "key": key}])[0] for n in (1, 2)]
        dbm.meta_set(self.db, records.COPIES, "1")
        return key, ids

    def update_entry(self, pull, iid, name):
        meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0])
        x = meta["problems"][0]
        self.db.execute("INSERT INTO sync_changes(import_id, meta_import, previous) VALUES(?, ?, ?)",
                        (pull, iid, records._enc({"path": "problems", "key": x["key"], "entry": dict(x)})))
        x["name"] = name
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (records._enc(meta), iid))

    def names(self):
        return [x["name"] for r in self.db.execute("SELECT meta FROM imports WHERE profile_id=? AND meta<>? ORDER BY id",
                                                   (self.pid, DAMAGED))
                for x in records._dec(r["meta"]).get("problems") or []]

    def test_a_later_pulls_change_of_an_earlier_entry_is_never_written_over(self):
        _, (one, _two) = self.entries()
        self.update_entry(self.pull_import(), one, "Changed since")
        quiet(records.merge_copies, self.db)
        self.assertEqual(self.names(), ["Changed since", "Problem 2"])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertTrue(dbm.meta_get(self.db, records.COPIES))

    def test_entries_a_pull_since_updated_alike_are_merged(self):
        _, ids = self.entries()
        pull = self.pull_import()
        for iid in ids:
            self.update_entry(pull, iid, "Problem 4")
        quiet(records.merge_copies, self.db)
        self.assertEqual(self.names(), ["Problem 4"])
        self.assertIsNone(dbm.meta_get(self.db, records.COPIES))

    def test_each_imports_changes_are_read_once(self):
        for n in (1, 2):
            self.pulled(f"fhir:Encounter/{n}", "V", problems=[{"name": "P", "key": f"fhir:Condition/{i}"} for i in range(30)])
        dbm.meta_set(self.db, records.COPIES, "1")
        asked = []
        self.db.set_trace_callback(lambda q: asked.append(q) if "FROM sync_changes WHERE meta_import" in q else None)
        self.addCleanup(self.db.set_trace_callback, None)
        quiet(records.merge_copies, self.db)
        self.assertLessEqual(len(asked), 2)
        self.assertEqual(len(self.names()), 30)

    # ---------------------------------------------------------------- lab results

    ROWS = {"Hemoglobin": ("g/dL", "fhir:Observation/hgb"), "Platelets": ("K/uL", "fhir:Observation/plt")}

    def lab(self, values, keys=None):
        """One pull's lab day of one report: values {test: value}. -> its labitem's id."""
        t = "2025-03-04T08:00:00"
        data = {"events": [{"id": "d", "t": t, "k": "lab", "title": "Results", "sub": "CBC", "key": "fhir:labday:2025-03-04"},
                           {"id": "li", "t": t, "k": "labitem", "title": "CBC", "hidden": True, "key": "fhir:DiagnosticReport/rep"}],
                "details": {"d": {"type": "labday", "ids": ["li"]},
                            "li": {"type": "result", "order": "CBC", "rows": [[n, str(v), self.ROWS[n][0], "", ""] for n, v in values.items()],
                                   "keys": keys or [self.ROWS[n][1] for n in values]}},
                "labs": [{"name": n, "unit": self.ROWS[n][0], "key": f"fhir:lab:{n}", "pts": [[t, v, None, None, "", str(v)]]}
                         for n, v in values.items()], "costs": []}
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, data, "sync", fmt="fhir")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
        dbm.meta_set(self.db, records.COPIES, "1")
        return self.db.execute("SELECT id FROM events WHERE import_id=? ORDER BY id DESC", (iid,)).fetchone()[0]

    def results(self):
        return sorted((records._dec(r["body"])[1] for r in self.db.execute("SELECT body FROM results WHERE profile_id=?", (self.pid,))
                       if r["body"] != DAMAGED))

    def change_rows(self, pull, eids, values):
        """A real update in place of the report's labitem, {test: value}, then its results in the labitems eids."""
        e = {"id": "li", "t": "2025-03-04T08:00:00", "k": "labitem", "title": "CBC", "hidden": True, "key": "fhir:DiagnosticReport/rep"}
        d = {"type": "result", "order": "CBC", "rows": [[n, str(v), self.ROWS[n][0], "", ""] for n, v in values.items()],
             "keys": [self.ROWS[n][1] for n in values]}
        with dbm.transaction(self.db):
            sync._update_in_place(self.db, self.pid, pull, [e], {"li": d}, {}, cid=self.conn, base="https://a.example/fhir")
            for eid in eids:   # each copy's results too, as the pull's own update of results does
                for p in self.db.execute("""SELECT r.id, r.body, s.body AS series FROM results r JOIN series s ON s.id = r.series_id
                                            JOIN events e ON e.import_id = r.import_id WHERE e.id=?""", (eid,)).fetchall():
                    t, v = records._dec(p["body"])[0], values[records._dec(p["series"])["name"]]
                    self.db.execute("UPDATE results SET body=? WHERE id=?", (records._enc([t, v, None, None, "", str(v)]), p["id"]))

    def change_one(self, pull, eid, values):
        """The same of one labitem alone, with its results."""
        iid = self.db.execute("SELECT import_id FROM events WHERE id=?", (eid,)).fetchone()[0]
        r = self.db.execute("SELECT body, detail FROM events WHERE id=?", (eid,)).fetchone()
        d, was = records._dec(r["detail"]), []
        for row in d["rows"]:
            if row[0] in values and row[1] != str(values[row[0]]):
                for p in self.db.execute("""SELECT r.id, r.body FROM results r JOIN series s ON s.id = r.series_id
                                            WHERE r.import_id=?""", (iid,)).fetchall():
                    point = records._dec(p["body"])
                    if point[5] == row[1]:
                        was.append([p["id"], point])
                        self.db.execute("UPDATE results SET body=? WHERE id=?",
                                        (records._enc([point[0], values[row[0]], None, None, "", str(values[row[0]])]), p["id"]))
        self.db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                        (pull, eid, records._enc({"body": records._dec(r["body"]), "detail": d, "results": was})))
        rows = [[x[0], str(values.get(x[0], x[1])), *x[2:]] for x in d["rows"]]
        self.db.execute("UPDATE events SET detail=? WHERE id=?", (records._enc({**d, "rows": rows}), eid))

    def test_lab_copies_a_pull_since_updated_alike_are_merged(self):
        a = self.lab({"Hemoglobin": 12})
        b = self.lab({"Hemoglobin": 13})
        self.change_rows(self.pull_import(), [a, b], {"Hemoglobin": 14})
        quiet(records.merge_copies, self.db)
        self.assertEqual(len(self.results()), 1)
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})
        self.assertIsNone(dbm.meta_get(self.db, records.COPIES))

    def test_a_later_pulls_change_of_an_earlier_row_is_never_written_over(self):
        a = self.lab({"Hemoglobin": 12})
        self.lab({"Hemoglobin": 13})
        self.change_one(self.pull_import(), a, {"Hemoglobin": 15})
        quiet(records.merge_copies, self.db)
        self.assertEqual(self.results(), [13, 15])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertTrue(dbm.meta_get(self.db, records.COPIES))

    def test_a_change_of_another_row_holds_up_no_lab_result(self):
        a = self.lab({"Hemoglobin": 12, "Platelets": 200})
        self.lab({"Hemoglobin": 13})
        self.change_one(self.pull_import(), a, {"Platelets": 250})
        quiet(records.merge_copies, self.db)
        self.assertEqual(self.results(), [13, 250])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})

    def test_lab_copies_of_a_connection_with_an_unreadable_or_unkeyed_record_are_left(self):
        for spoil in ("unreadable", "unkeyed row"):
            with self.subTest(spoil):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                self.lab({"Hemoglobin": 12})
                self.lab({"Hemoglobin": 13})
                if spoil == "unreadable":
                    self.damage(self.pulled("fhir:Encounter/9", "Another")[1])
                else:
                    self.lab({"Platelets": 200}, keys=["fhir:#req-1|Observation/plt"])
                before = self.results()
                quiet(records.merge_copies, self.db)
                self.assertEqual(self.results(), before)
                self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})

    def test_lab_copies_half_merged_are_put_back(self):
        a = self.lab({"Hemoglobin": 12})
        self.lab({"Hemoglobin": 13})
        with dbm.transaction(self.db):   # an upload's, read only once a labitem left holding nothing goes
            up = records.store(self.db, self.pid, {"events": [{"id": 1, "t": "2020-01-01", "k": "visit", "title": "Old"}],
                                                   "details": {"1": {"type": "note"}}}, "upload")
        self.db.execute("UPDATE events SET detail=? WHERE import_id=?", (DAMAGED, up))
        labs = lambda: [tuple(r) for r in self.db.execute("""SELECT id, body, detail FROM events WHERE profile_id=? AND import_id<>?
                                                             ORDER BY id""", (self.pid, up))]
        before = labs(), self.results()
        out = quiet(records.merge_copies, self.db)
        self.assertEqual((labs(), self.results()), before)
        self.assertEqual(out["results"], 0)
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertTrue(self.row(a))

    def test_an_unreadable_detail_or_cost_between_copies_keeps_them_apart(self):
        for column in ("detail", "cost"):
            with self.subTest(column):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                ids = [self.pulled("fhir:Encounter/1", f"Visit {n}")[1] for n in (1, 2, 3)]
                self.db.execute(f"UPDATE events SET {column}=? WHERE id=?", (DAMAGED, ids[1]))
                dbm.meta_set(self.db, records.COPIES, "1")
                quiet(records.merge_copies, self.db)
                self.assertEqual(list(self.visits()), ids)
                self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})

    # ---------------------------------------------------------------- servers

    def test_copies_of_two_servers_stay_two_records(self):
        def ver(server):
            return {"server": server}
        ids = []
        for n, server in enumerate(("a", "b", "a", "b"), 1):
            url = f"http://{server}.example/fhir"
            _, eid = self.pulled(f"fhir:{url}#req-{n}|Encounter/1", f"{server} {n}",
                                 problems=[{"name": f"{server} {n}", "key": f"fhir:{url}#req-{n}|Condition/1"}])
            ids.append(eid)
        self.mark()
        self.repair()
        self.assertEqual(self.visits(), {ids[0]: "a 3", ids[1]: "b 4"})
        self.assertEqual(self.names(), ["a 3", "b 4"])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})

    def test_lab_copies_of_two_servers_stay_two_results(self):
        for server, v in (("a", 12), ("b", 13)):
            eid = self.lab({"Hemoglobin": v})
            body = records._dec(self.db.execute("SELECT body FROM events WHERE id=?", (eid,)).fetchone()[0])
            self.db.execute("UPDATE events SET body=? WHERE id=?",
                            (records._enc({**body, "ver": {"server": f"http://{server}.example/fhir"}}), eid))
        quiet(records.merge_copies, self.db)
        self.assertEqual(self.results(), [12, 13])

    # ---------------------------------------------------------------- what moves with a key

    def test_an_unreadable_correction_or_mark_is_counted_until_it_has_moved(self):
        old, new = "fhir:#req-1|Encounter/1", "fhir:Encounter/1"
        self.pulled(old, "Visit")
        with dbm.transaction(self.db):
            eid = edits._insert(self.db, self.pid, None, "hide", old, {"was": {}})
        mark = self.db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, at) VALUES(?, ?, ?, ?, 1)",
                               (self.pid, oop.target_hash(old), crypto.enc(old), records._enc({"hsa": "HSA"}))).lastrowid
        appeal = self.db.execute("""INSERT INTO claim_appeals(profile_id, body, created_name, created) VALUES(?, ?, ?, 0)""",
                                 (self.pid, appeals._enc({"claim": old}), crypto.enc("Ada"))).lastrowid
        cells = (("edits", "value", eid), ("cost_marks", "target_key", mark), ("claim_appeals", "body", appeal))
        was = {}
        for table, column, i in cells:
            was[table] = self.db.execute(f"SELECT {column} FROM {table} WHERE id=?", (i,)).fetchone()[0]
            self.db.execute(f"UPDATE {table} SET {column}=? WHERE id=?",
                            (crypto.FIELD + "AAAA" if column == "target_key" else DAMAGED, i))
        self.mark()
        for _ in range(2):
            self.repair()
            self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 3})
            self.assertTrue(dbm.meta_get(self.db, records.STAMPED_KEYS))
            self.assertTrue(dbm.meta_get(self.db, records.COPIES))
        kept = dbm.meta_get(self.db, "fhir_stamped_moves")
        self.assertTrue(kept.startswith(crypto.FIELD), "sealed")
        for table, column, i in cells:
            self.db.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (was[table], i))
        self.repair()
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})
        self.assertEqual(crypto.dec(self.db.execute("SELECT target_key FROM edits WHERE id=?", (eid,)).fetchone()[0]), new)
        self.assertEqual(crypto.dec(self.db.execute("SELECT target_key FROM cost_marks WHERE id=?", (mark,)).fetchone()[0]), new)
        self.assertEqual(records._dec(self.db.execute("SELECT body FROM claim_appeals WHERE id=?", (appeal,)).fetchone()[0])["claim"], new)
        for name in ("fhir_stamped_moves", records.STAMPED_KEYS, records.COPIES):
            self.assertIsNone(dbm.meta_get(self.db, name), name)

    def test_marks_are_left_alone_while_keying_is_unfinished(self):
        self.pulled("fhir:Encounter/1", "Visit")
        self.damage(self.pulled("fhir:#req-2|Encounter/2", "Another")[1])
        for key, at in (("fhir:Encounter/1", 1), ("fhir:#req-1|Encounter/1", 2)):
            self.db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, at) VALUES(?, ?, ?, ?, ?)",
                            (self.pid, oop.target_hash(key), crypto.enc(key), records._enc({"hsa": "HSA"}), at))
        marks = lambda: [tuple(r) for r in self.db.execute("SELECT * FROM cost_marks ORDER BY id")]
        before = marks()
        self.mark()
        self.repair()
        self.assertEqual(marks(), before)

    def test_an_unreadable_import_is_counted_once(self):
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, {"events": [
                {"id": n, "t": "2025-01-01", "k": "visit", "title": "V", "key": f"fhir:#req-{n}|Encounter/{n}"} for n in range(5)]}, "upload")
            self.db.execute("UPDATE imports SET connection_id=?, meta=? WHERE id=?", (self.conn, DAMAGED, iid))
        self.mark()
        self.repair()
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})

    # ---------------------------------------------------------------- corrections.json and milestones

    def corrections(self, text):
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "corrections.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        patch = mock.patch.dict(os.environ, SANGUITY_CORRECTIONS=path)
        patch.start()
        self.addCleanup(patch.stop)
        return path

    GOOD = json.dumps({"milestones": [{"date": "2026-01-15", "label": "Diagnosis"}],
                       "not_hospital_stays": [{"date": "2026-03-01", "org": "Example Health"}]})

    def milestones_of(self, pid):
        return [m["label"] for m in settings.stored(self.db, "profile", pid).get("milestones") or []]

    def test_an_unreadable_corrections_file_stops_no_start_and_is_tried_again(self):
        path = self.corrections("{ not json")
        for _ in range(2):
            start()
            for module in (edits, milestones):
                self.assertEqual(module.repair_state(self.db), {"owed": False, "left": 1}, module.__name__)
        self.assertIsNone(dbm.meta_get(self.db, edits.MIGRATED))
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.GOOD)
        start()
        for module in (edits, milestones):
            self.assertEqual(module.repair_state(self.db), {"owed": False, "left": 0}, module.__name__)
        self.assertEqual(self.milestones_of(self.pid), ["Diagnosis"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM edits WHERE profile_id=?", (self.pid,)).fetchone()[0], 1)

    def unreadable_then_mended(self, meanwhile):
        self.pulled("fhir:Encounter/1", "Visit", milestones=[{"date": "2026-02-01", "label": "Surgery"}])
        path = self.corrections("{ not json")
        start()
        self.assertEqual(self.milestones_of(self.pid), ["Surgery"])
        meanwhile()
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.GOOD)
        start()
        self.assertEqual(milestones.repair_state(self.db), {"owed": False, "left": 0})

    def test_the_files_milestones_arrive_though_the_records_hold_more_since(self):
        self.unreadable_then_mended(lambda: self.pulled("fhir:Encounter/2", "Later",
                                                       milestones=[{"date": "2026-03-01", "label": "Later"}]))
        self.assertEqual(self.milestones_of(self.pid), ["Diagnosis", "Surgery"])

    def test_milestones_changed_since_are_the_persons(self):
        self.unreadable_then_mended(lambda: settings.put(self.db, "milestones", [{"date": "2026-05-01", "label": "Mine"}],
                                                         "profile", self.pid))
        self.assertEqual(self.milestones_of(self.pid), ["Mine"])
        self.assertNotIn("Mine", dbm.meta_get(self.db, "milestones_waiting") or "")

    def test_a_damaged_imports_meta_stops_no_start(self):
        iid, _ = self.pulled("fhir:Encounter/1", "Visit", milestones=[{"date": "2026-02-01", "label": "Surgery"}])
        was = self.db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0]
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (DAMAGED, iid))
        other = prof.create_profile(self.db, "Bea (fictional)")
        with dbm.transaction(self.db):
            records.store(self.db, other, {"events": [], "milestones": [{"date": "2026-02-02", "label": "Theirs"}]}, "upload")
        for _ in range(2):
            start()
            self.assertEqual(milestones.repair_state(self.db), {"owed": False, "left": 1})
        self.assertEqual(self.milestones_of(other), ["Theirs"])
        settings.put(self.db, "milestones", [], "profile", other)   # removed since: stays removed
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (was, iid))
        start()
        self.assertEqual(milestones.repair_state(self.db), {"owed": False, "left": 0})
        self.assertEqual((self.milestones_of(self.pid), self.milestones_of(other)), (["Surgery"], []))

    def test_a_corrections_file_waiting_for_a_profile_is_owed(self):
        self.db.execute("DELETE FROM profiles")
        self.corrections(self.GOOD)
        for module, repair in ((edits, edits.migrate_corrections), (milestones, milestones.migrate)):
            quiet(repair, self.db)
            self.assertEqual(module.repair_state(self.db), {"owed": True, "left": 0}, module.__name__)

    # ---------------------------------------------------------------- uploads that stop or don't

    def test_only_a_full_disk_stops_the_uploads_after_one(self):
        (bad, _), (good, kept) = self.upload(), self.upload()
        real = uploads.rewrite

        def failing(how):
            def rewrite(db, pid, up, *a):
                if up == bad:
                    raise OSError(how, os.strerror(how))
                return real(db, pid, up, *a)
            return mock.patch.object(uploads, "rewrite", rewrite)   # weakened: one upload fails as a disk would, the rest are really rewritten
        def no_room(*a, **k):
            raise OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(crypto, "StreamWriter", no_room):   # weakened: a full disk is made: how rewritten says it is asked (as the child that writes the copy says it)
            got = uploads.rewritten(None, crypto.keyring.path, "a", "b", "server.cycle_tracking:_stripped", [[]])
        self.assertTrue(uploads.RewriteFailed(got[1]).full)
        with failing(errno.ENOSPC):
            self.assertEqual(quiet(cycle_tracking.strip_old, self.db), 0)
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": True, "left": 0})
        self.assertIn(b"SexualActivity", crypto.read_file(kept))
        with failing(errno.EIO):
            self.assertEqual(quiet(cycle_tracking.strip_old, self.db), 1)
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 1})
        self.assertNotIn(b"SexualActivity", crypto.read_file(kept))
        self.assertEqual(quiet(cycle_tracking.strip_old, self.db), 1, "tried again")

    # ---------------------------------------------------------------- a key added, the older one dropped

    def keys(self, *keys):
        with open(crypto.keyring.path, "wb") as f:
            f.write(b"".join(base64.b64encode(k) + b"\n" for k in keys))
        crypto.keyring.reset()

    def rotate(self, step):
        """A new key added, step (a start, a reencrypt) with both, then the older one dropped. Put back after."""
        old, _ = crypto.keyring.load()
        new = os.urandom(32)

        def back():
            self.keys(old, new)
            db = dbm.connect()
            try:
                atrest.seal_everything(db)
            finally:
                db.close()
            self.keys(old)
        self.keys(new, old)
        self.addCleanup(back)
        step()
        self.keys(new)

    def test_an_upload_noted_as_unreadable_stays_noted_through_a_new_key(self):
        up, path = self.upload()
        os.remove(path)
        quiet(cycle_tracking.strip_old, self.db)
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 1})
        self.rotate(start)
        start()
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 1})
        crypto.write_file(path, b'<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n</HealthData>\n')
        start()
        self.assertNotIn(b"SexualActivity", crypto.read_file(path))
        self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 0})

    def test_what_a_deletion_still_owes_is_kept_through_a_new_key(self):
        cycle_tracking._set_owed(self.db, {self.pid: None})
        dbm.meta_set(self.db, cycle_tracking.RESTORED, crypto.enc(json.dumps([self.pid])))
        for name in (cycle_tracking.OWED, cycle_tracking.RESTORED):
            self.addCleanup(dbm.meta_set, self.db, name, None)
        self.rotate(lambda: atrest.seal_everything(self.db))
        self.assertEqual(cycle_tracking._owed(self.db), {self.pid: None})
        self.assertEqual(json.loads(crypto.dec(dbm.meta_get(self.db, cycle_tracking.RESTORED))), [self.pid])

    def test_the_keys_still_to_move_are_kept_through_a_new_key(self):
        old = "fhir:#req-1|Encounter/1"
        self.pulled(old, "Visit")
        with dbm.transaction(self.db):
            eid = edits._insert(self.db, self.pid, None, "hide", old, {"was": {}})
        self.db.execute("UPDATE edits SET value=? WHERE id=?", (DAMAGED, eid))
        self.mark()
        self.repair()
        self.rotate(lambda: atrest.seal_everything(self.db))
        self.db.execute("UPDATE edits SET value=? WHERE id=?", (records._enc({"was": {}}), eid))
        self.repair()
        self.assertEqual(crypto.dec(self.db.execute("SELECT target_key FROM edits WHERE id=?", (eid,)).fetchone()[0]),
                         "fhir:Encounter/1")

    def test_a_note_of_these_repairs_sealed_with_a_key_thats_gone_stops_no_start(self):
        gone = crypto.FIELD + base64.b64encode(b"none" + bytes(40)).decode()
        self.pulled("fhir:#req-1|Encounter/1", "Visit")
        for name in (records.MOVES, cycle_tracking.REFUSALS, cycle_tracking.OWED, cycle_tracking.RESTORED):
            self.addCleanup(dbm.meta_set, self.db, name, None)
        for name in (records.MOVES, cycle_tracking.REFUSALS, cycle_tracking.OWED):
            dbm.meta_set(self.db, name, gone)
        dbm.meta_set(self.db, records.STAMPED_KEYS, "1")
        start()
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertEqual(dbm.meta_get(self.db, records.MOVES), gone)

    # ---------------------------------------------------------------- the server a copy names

    def test_a_record_naming_no_server_and_one_naming_another_are_one(self):
        """As a pull has it (sync._theirs, #1021): none, or the connection's own, is this source's."""
        ids = []
        for n, source in ((1, ""), (2, "https://named.example/fhir")):
            ids.append(self.pulled(f"fhir:{source}#req-{n}|Encounter/1", f"Visit {n}",
                                   problems=[{"name": f"Problem {n}", "key": f"fhir:{source}#req-{n}|Condition/1"}])[1])
        self.mark()
        self.repair()
        self.assertEqual(self.visits(), {ids[0]: "Visit 2"})
        self.assertEqual(self.names(), ["Problem 2"])

    def test_an_entry_of_another_server_or_of_none_is_never_removed_between_two(self):
        def entry(name, server):
            return {"name": name, "key": "fhir:Condition/1", **({"ver": {"server": f"http://{server}.example"}} if server else {})}
        for other in ("b", ""):
            with self.subTest(other or "none"):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                for n, entries in enumerate(([entry("a1", "a")], [entry("a2", "a"), entry("theirs", other)], [entry("b3", "b")]), 1):
                    self.pulled(f"fhir:Encounter/{n}", "V", problems=entries)
                dbm.meta_set(self.db, records.COPIES, "1")
                quiet(records.merge_copies, self.db)
                self.assertEqual(self.names(), ["a2", "b3"] if other else ["a2", "theirs", "b3"])   # (b's two are one)

    def test_marks_of_two_servers_are_never_joined(self):
        for n, server in enumerate(("a", "b"), 1):
            self.pulled(f"fhir:http://{server}.example/fhir#req-{n}|Encounter/1", server)
        for key, at in (("fhir:Encounter/1", 1), ("fhir:http://b.example/fhir#req-2|Encounter/1", 2)):
            self.db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, at) VALUES(?, ?, ?, ?, ?)",
                            (self.pid, oop.target_hash(key), crypto.enc(key), records._enc({"hsa": "HSA"}), at))
        self.mark()
        self.repair()
        self.assertEqual(sorted(r[0] for r in self.db.execute("SELECT at FROM cost_marks")), [1, 2])

    def test_each_snapshot_of_a_lab_event_is_mapped_once(self):
        both = {"Hemoglobin": 12, "Platelets": 200}
        a, b = self.lab(both), self.lab(both)
        for n in range(3):
            self.change_rows(self.pull_import(), [a, b], {"Hemoglobin": 13 + n, "Platelets": 200})
        asked = []
        real = sync._by_row
        with mock.patch.object(sync, "_by_row", lambda d: (asked.append(1), real(d))[1]):   # weakened: counts its calls and calls the real one
            quiet(records.merge_copies, self.db)
        self.assertLessEqual(len(asked), 2 * 4, "two lab events, each three changes and what it says now")
        self.assertEqual(len(self.results()), 2)

    # ---------------------------------------------------------------- which copies are one record

    def imported(self, kind, *imports, both=False):
        """The connection's imports, each holding these copies of one record of this kind, (number, server it names or
        "" for none): an event, a list's entry, or a lab result's row in a labitem of its own. A third says what the copy
        says (else its number's own words); a lab result whose value is text has no point to find its row by. both: each
        report holds platelets too, 100 + the number. -> their ids"""
        t, ids = "2025-03-04T09:00:00", []
        for held in imports:
            ver = lambda server: {"ver": {"server": server}} if server else {}   # noqa: E731
            other = f"fhir:Encounter/u{next(self.serial)}"
            data = {"events": [{"id": "u", "t": t, "k": "visit", "title": "Unrelated", "key": other}],
                    "problems": [{"name": "Unrelated", "key": f"fhir:Condition/{other[-2:]}"}]}
            if kind == "events":
                data["events"] += [{"id": f"c{n}", "t": t, "k": "visit", "title": f"copy {(said or [n])[0]}",
                                    "key": "fhir:Encounter/1", **ver(server)} for n, server, *said in held]
            elif kind == "lists":
                data["problems"] += [{"name": f"copy {(said or [n])[0]}", "key": "fhir:Condition/1", **ver(server)}
                                     for n, server, *said in held]
            else:
                data["events"] += [{"id": "d", "t": t, "k": "lab", "title": "Results", "sub": "CBC", "key": "fhir:labday:2025-03-04"}]
                data["details"], pts = {"d": {"type": "labday", "ids": [f"li{c[0]}" for c in held]}}, []
                for c in held:
                    n, server, value = c[0], c[1], str(c[2]) if len(c) > 2 else str(10 + c[0])
                    data["events"].append({"id": f"li{n}", "t": t, "k": "labitem", "title": "CBC", "hidden": True,
                                           "key": "fhir:DiagnosticReport/rep", **ver(server)})
                    data["details"][f"li{n}"] = {"type": "result", "order": "CBC", "keys": [self.ROWS["Hemoglobin"][1]],
                                                 "rows": [["Hemoglobin", value, "g/dL", "", ""]]}
                    if value.isdigit():
                        pts.append([t, int(value), None, None, "", value])
                    if both:
                        data["details"][f"li{n}"]["keys"].append(self.ROWS["Platelets"][1])
                        data["details"][f"li{n}"]["rows"].append(["Platelets", str(100 + n), "K/uL", "", ""])
                data["labs"] = [{"name": "Hemoglobin", "unit": "g/dL", "key": "fhir:lab:Hemoglobin", "pts": pts}] if pts else []
                if both:
                    data["labs"].append({"name": "Platelets", "unit": "K/uL", "key": "fhir:lab:Platelets",
                                         "pts": [[t, 100 + c[0], None, None, "", str(100 + c[0])] for c in held]})
                data["costs"] = []
            with dbm.transaction(self.db):
                iid = records.store(self.db, self.pid, data, "sync", fmt="fhir")
                self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
            ids.append(iid)
        return ids

    def merge(self):
        dbm.meta_set(self.db, records.COPIES, "1")   # (kept while anything is left: every start runs it again)
        quiet(records.merge_copies, self.db)

    def spoil(self, kind, iid, n):
        """Copy n, in import iid, made unreadable (its event, or its import's lists). -> what mends it"""
        if kind == "lists":
            table, column, i = "imports", "meta", iid
        else:
            table, i = "events", next(r["id"] for r in self.db.execute("SELECT id, body, detail FROM events WHERE import_id=?", (iid,))
                                      if (records._dec(r["body"])["title"] == f"copy {n}" if kind == "events" else
                                          str(10 + n) in [x[1] for x in (records._dec(r["detail"]) or {}).get("rows") or []]))
            column = "body" if kind == "events" else "detail"
        was = self.db.execute(f"SELECT {column} FROM {table} WHERE id=?", (i,)).fetchone()[0]
        self.db.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (DAMAGED, i))
        return lambda: self.db.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (was, i))

    def end(self, kind, ids):
        """(left, history): each copy's record left, [(which import's, its number)], and what the undo copies hold,
        [(which pull's, on which import's record, a number)]; imports by their place in ids."""
        at = {iid: n for n, iid in enumerate(ids)}
        num = lambda words: int(words.split()[-1])   # noqa: E731
        changes = lambda where, i: self.db.execute(f"SELECT import_id, previous FROM sync_changes WHERE {where}=?", (i,)).fetchall()   # noqa: E731
        left, history = [], []
        for iid in ids:
            if kind == "lists":
                meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0])
                left += [(at[iid], num(x["name"])) for x in meta.get("problems") or [] if x["key"] == "fhir:Condition/1"]
                history += [(at.get(r["import_id"], -1), at[iid], num(records._dec(r["previous"])["entry"]["name"]))
                            for r in changes("meta_import", iid)]
            elif kind == "events":
                for e in self.db.execute("SELECT id, body FROM events WHERE import_id=? ORDER BY id", (iid,)).fetchall():
                    body = records._dec(e["body"])
                    if body["key"] == "fhir:Encounter/1":
                        left.append((at[iid], num(body["title"])))
                        history += [(at[r["import_id"]], at[iid], num(records._dec(r["previous"])["body"]["title"]))
                                    for r in changes("event_id", e["id"])]
            else:
                for r in self.db.execute("SELECT body FROM results WHERE import_id=? ORDER BY id", (iid,)).fetchall():
                    left.append((at[iid], records._dec(r["body"])[1] - 10))
                for e in self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchall():
                    for r in changes("event_id", e["id"]):
                        history += [(at[r["import_id"]], at[iid], point[1] - 10)
                                    for _, point in records._dec(r["previous"]).get("results") or []]
        return sorted(left), sorted(history)

    def table(self, imports, left):
        """One row of the rule's table, for events, list entries and lab results: the copies left, every other one in
        the undo copies; the same at the next start; and the same with any one of them, or an unrelated record,
        unreadable at first and mended before the next start."""
        held, n = [], 0
        for servers in imports:
            held.append([(n + i + 1, server) for i, server in enumerate(servers)])
            n += len(servers)
        for kind in ("events", "lists", "labs"):
            whole = None
            for spoilt in [None, *range(1, n + 1), "unrelated"]:
                with self.subTest(kind, unreadable_at_first=spoilt):
                    self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                    ids = self.imported(kind, *held)
                    mend = None
                    if spoilt == "unrelated":   # a record of the same connection that is no copy of these
                        extra = self.imported(kind if kind == "lists" else "events", [])[0]
                        if kind == "lists":
                            mend = self.spoil(kind, extra, 0)
                        else:
                            e = self.db.execute("SELECT id FROM events WHERE import_id=?", (extra,)).fetchone()[0]
                            body = self.damage(e)
                            mend = lambda: self.mend(e, body)   # noqa: E731
                    elif spoilt:
                        mend = self.spoil(kind, ids[next(i for i, c in enumerate(held) if spoilt in [x[0] for x in c])], spoilt)
                    self.merge()
                    if mend:
                        self.merge()   # (a start with it still unreadable)
                        mend()
                        self.merge()
                    got = self.end(kind, ids)
                    if whole is None:
                        whole = got
                        self.assertEqual(sorted(x[1] for x in got[0]), left)
                        self.assertEqual({x[2] for x in got[1]} | set(left), set(range(1, n + 1)), "removed only with an undo copy")
                        self.merge()
                        self.assertEqual(self.end(kind, ids), got, "the same at the next start")
                    else:
                        self.assertEqual(got, whole, "as if all had been read at once")

    OWN = "https://a.example/fhir"   # the connection's own address, exactly
    B, C = "https://b.example/fhir", "https://c.example/fhir"

    def test_one_import_holding_own_and_anothers_leaves_both(self):
        self.table([[self.OWN, self.B]], [1, 2])

    def test_one_import_holding_an_unnamed_one_and_anothers_leaves_both(self):
        self.table([["", self.B]], [1, 2])

    def test_another_servers_then_own_leaves_both(self):
        for own in (self.OWN, ""):
            self.table([[self.B], [own]], [1, 2])

    def test_own_anothers_own_leaves_the_latest_own_and_the_other(self):
        for own in (self.OWN, ""):
            self.table([[own], [self.B], [own]], [2, 3])

    def test_own_or_unnamed_then_another_servers_is_one(self):
        for own in (self.OWN, ""):
            self.table([[own], [self.B]], [2])

    def test_two_other_servers_are_never_joined(self):
        self.table([[self.B], [self.C]], [1, 2])
        self.table([[self.OWN], [self.B], [self.C]], [1, 2, 3])

    def test_unnamed_then_own_is_one(self):
        self.table([[""], [self.OWN]], [2])

    def test_own_then_own_beside_anothers_leaves_the_latest_own_and_the_other(self):
        self.table([[self.OWN], [self.OWN, self.B]], [2, 3])

    def test_an_own_copy_a_later_pull_changed_is_from_that_pull(self):
        """So not earlier than the other server's: both stay."""
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                ids = self.imported(kind, [(1, self.OWN)], [(2, self.B)])
                pull = self.pull_import()
                if kind == "events":
                    e = self.db.execute("SELECT id FROM events WHERE import_id=? ORDER BY id DESC", (ids[0],)).fetchone()[0]
                    self.update(pull, e, "copy 3")
                elif kind == "lists":
                    meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (ids[0],)).fetchone()[0])
                    was = dict(meta["problems"][1])
                    meta["problems"][1]["name"] = "copy 3"
                    self.db.execute("UPDATE imports SET meta=? WHERE id=?", (records._enc(meta), ids[0]))
                    self.db.execute("INSERT INTO sync_changes(import_id, meta_import, previous) VALUES(?, ?, ?)",
                                    (pull, ids[0], records._enc({"path": "problems", "key": was["key"], "entry": was})))
                    ids = ids[1:] + ids[:1]   # (the unrelated entry is first: the change is told apart by its key)
                else:
                    e = self.db.execute("SELECT id FROM events WHERE import_id=? ORDER BY id DESC", (ids[0],)).fetchone()[0]
                    self.change_one(pull, e, {"Hemoglobin": 13})
                self.merge()
                table = "imports" if kind == "lists" else "events"
                if kind == "lists":
                    names = [x["name"] for r in self.db.execute(f"SELECT meta FROM {table} WHERE profile_id=?", (self.pid,))
                             for x in records._dec(r["meta"]).get("problems") or [] if x["key"] == "fhir:Condition/1"]
                    self.assertEqual(sorted(names), ["copy 2", "copy 3"])
                elif kind == "events":
                    self.assertEqual(sorted(t for t in self.visits().values() if t != "Unrelated"), ["copy 2", "copy 3"])
                else:
                    self.assertEqual(self.results(), [12, 13])

    def test_an_own_lab_copy_whose_row_has_no_point_still_counts(self):
        ids = self.imported("labs", [(1, self.OWN)], [(2, self.B)], [(3, self.OWN, "text")])
        self.merge()
        self.assertEqual(self.end("labs", ids)[0], [(0, 1), (1, 2)])

    def test_a_removed_entrys_earlier_change_is_never_undone_into_anothers(self):
        ids = self.imported("lists", [(1, self.OWN)], [(2, self.OWN), (3, self.B)])
        pull = self.pull_import()
        meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (ids[1],)).fetchone()[0])
        was = {**meta["problems"][1], "name": "copy 9"}
        self.db.execute("INSERT INTO sync_changes(import_id, meta_import, previous) VALUES(?, ?, ?)",
                        (pull, ids[1], records._enc({"path": "problems", "key": was["key"], "entry": was})))
        ids += self.imported("lists", [(4, self.OWN)])
        self.merge()
        self.assertEqual(self.end("lists", ids)[0], [(0, 4), (1, 3)])
        with dbm.transaction(self.db):
            sync.unapply(self.db, pull)
        self.assertEqual(self.end("lists", ids)[0], [(0, 4), (1, 3)])

    def test_entries_are_left_where_an_undo_would_write_one_over_anothers(self):
        """An undo puts a list's entry back into every entry of its key in the import (sync.unapply): no undo copy goes to
        an import that keeps another of the key."""
        for later in (self.OWN, self.B):
            with self.subTest(later):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                ids = self.imported("lists", [(1, self.OWN), (2, self.B)], [(3, later)])
                self.merge()
                self.merge()
                self.assertEqual(self.end("lists", ids), ([(0, 1), (0, 2), (1, 3)], []))
                self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})

    def test_entries_are_merged_once_the_others_have_left_the_import(self):
        ids = self.imported("lists", [(1, self.C)], [(2, self.C), (3, self.B)], [(4, self.B)])
        self.merge()
        self.assertEqual(self.end("lists", ids)[0], [(0, 2), (1, 4)])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})
        with dbm.transaction(self.db):
            sync.unapply(self.db, ids[2])
        self.assertEqual(self.end("lists", ids)[0], [(0, 2), (1, 3)])

    def test_a_mark_on_a_key_own_and_another_servers_stay_apart_under_is_left(self):
        self.imported("events", [(1, self.B)], [(2, self.OWN)])
        for key, at in (("fhir:Encounter/1", 1), ("fhir:#req-2|Encounter/1", 2)):
            self.db.execute("INSERT INTO cost_marks(profile_id, target, target_key, value, at) VALUES(?, ?, ?, ?, ?)",
                            (self.pid, oop.target_hash(key), crypto.enc(key), records._enc({"hsa": "HSA"}), at))
        self.merge()
        self.assertEqual(sorted(r[0] for r in self.db.execute("SELECT at FROM cost_marks")), [1, 2])

    # ---------------------------------------------------------------- what the next start reads

    def elsewhere(self):
        """A record of another connection nobody can read: the merge runs again at every start."""
        with dbm.transaction(self.db):
            conn = self.db.execute("""INSERT INTO connections(profile_id, source, issuer, fhir_base, state, created)
                VALUES(?, 'Other', 'https://d.example/fhir', 'https://d.example/fhir', 'active', 0)""", (self.pid,)).lastrowid
            iid = records.store(self.db, self.pid, {"events": [{"id": 1, "t": "2025-01-01", "k": "visit", "title": "Other",
                                                              "key": "fhir:Encounter/other"}]}, "sync")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (conn, iid))
        self.damage(self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()[0])

    def event_of(self, iid, which=-1):
        """An import's event, by its place: a lab's copies come last."""
        return [r[0] for r in self.db.execute("SELECT id FROM events WHERE import_id=? ORDER BY id", (iid,))][which]

    def undo(self, pull):
        with dbm.transaction(self.db):
            sync.unapply(self.db, pull)

    def three_starts(self):
        """-> the tables' rows after the first start; the second and third must leave them so."""
        self.merge()
        first = rows(self.db)
        for n in (2, 3):
            self.merge()
            self.assertEqual(rows(self.db), first, f"start {n}")
        return first

    def lab_copies(self, values, changed, to):
        """Imports of one lab result, own, own... then b's, and a pull changing one's value. -> the pull's import"""
        servers = [self.OWN] * (len(values) - 1) + [self.B]
        ids = self.imported("labs", *[[(n + 1, server, v)] for n, (server, v) in enumerate(zip(servers, values))])
        pull = self.pull_import()
        self.change_one(pull, self.event_of(ids[changed]), {"Hemoglobin": to})
        return pull

    def test_the_latest_lab_copys_later_change_is_kept(self):
        for values, found in (((5, 6, 8), 6), ((11, 5, 8), 5)):
            with self.subTest(values):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                self.elsewhere()
                pull = self.lab_copies(values, 1, 11)
                self.three_starts()
                self.assertEqual(self.results(), [8, 11])
                self.undo(pull)
                self.assertEqual(self.results(), sorted([8, found]), "undone as before the merge")

    def test_a_removed_lab_copys_later_change_still_dates_the_one_kept(self):
        self.elsewhere()
        pull = self.lab_copies((5, 2, 5, 4), 1, 5)
        self.three_starts()
        self.assertEqual(self.results(), [4, 5])
        self.undo(pull)
        self.assertEqual(self.results(), [4, 5], "nothing of the one kept to put back")

    def test_a_removed_events_later_change_still_dates_the_one_kept(self):
        self.elsewhere()
        ids = self.imported("events", [(1, "", 5)], [(2, "", 2)], [(3, "", 5)], [(4, self.B, 4)])
        pull = self.pull_again("fhir:Encounter/1", "copy 5")   # (changes only the one saying otherwise)
        self.assertEqual(self.history(self.event_of(ids[1])), [(pull, "copy 2")])
        self.three_starts()
        titles = lambda: sorted(t for t in self.visits().values() if t != "Unrelated")   # noqa: E731
        self.assertEqual(titles(), ["copy 4", "copy 5"])
        self.undo(pull)
        self.assertEqual(titles(), ["copy 4", "copy 5"], "nothing of the one kept to put back")

    def test_a_removed_entrys_later_change_still_dates_the_one_kept(self):
        """Its change later than every import kept: written where a pull writes, the first of the key in an import."""
        self.elsewhere()
        ids = self.imported("lists", [(1, self.OWN, 5)], [(2, self.OWN, 2), (3, self.OWN, 5)], [(4, self.B, 4)])
        pull = self.pull_import()
        with dbm.transaction(self.db):
            sync._apply_meta(self.db, pull, [(ids[1], "problems", "fhir:Condition/1",
                                              {"name": "copy 5", "key": "fhir:Condition/1", "ver": {"server": self.OWN}})])
        self.three_starts()
        names = lambda: sorted(n for n in self.names() if n != "Unrelated")   # noqa: E731
        self.assertEqual(names(), ["copy 4", "copy 5"])
        self.undo(pull)
        self.assertEqual(names(), ["copy 4", "copy 5"], "nothing of the one kept to put back")

    def random_history(self, rnd, kind):
        """A few imports of one record's copies, then pulls changing some (now and then one between). The first imports
        hold the connection's own alone, then other servers' too, mostly one: where own copies can join another's.
        -> what was done"""
        theirs = [self.B] if rnd.random() < 0.8 else [self.B, self.C]
        count = rnd.randint(3, 5)
        first = rnd.randint(1, count - 1)   # the first import holding another server's
        plan = ["import"] * count + ["pull"] * rnd.randint(1, 2)
        if rnd.random() < 0.3:
            plan.insert(rnd.randint(1, count), "pull")
        ids, told, n = [], [], 0
        for step in plan:
            if step == "import":
                held, one = [], rnd.random() < 0.7   # one: all of this import's copies are one source's
                for i in range(rnd.choice((1, 1, 1, 2, 2, 3))):
                    if i == 0 or not one:
                        other = len(ids) == first and not i or len(ids) > first and rnd.random() < 0.4
                        source = theirs if other else ["", self.OWN]
                    n += 1
                    held.append((n, rnd.choice(source), rnd.choice((2, 5))))
                ids += self.imported(kind, held)
                told.append(("import", held))
                continue
            at, words, pull = rnd.randrange(len(ids)), rnd.choice((2, 5)), self.pull_import()
            told.append(("pull, at import", at, words))
            if kind == "labs":   # (change_one finds a result by its value: one two reports hold would change both)
                held = [d["rows"][0][1] for r in self.db.execute("SELECT detail FROM events WHERE import_id=? ORDER BY id", (ids[at],))
                        if "rows" in (d := records._dec(r[0]) or {})]
                if held.count(held[-1]) == 1:
                    self.change_one(pull, self.event_of(ids[at]), {"Hemoglobin": words})
            elif kind == "events" and rnd.random() < 0.3:   # a real pull's update of every copy of its source
                with dbm.transaction(self.db):
                    sync._update_in_place(self.db, self.pid, pull, [{"id": "v", "t": "2025-03-04T09:00:00", "k": "visit",
                                          "title": f"copy {words}", "key": "fhir:Encounter/1"}], {}, {}, cid=self.conn,
                                          base=self.OWN)
            elif kind == "events":   # or of one copy alone
                self.update(pull, self.event_of(ids[at]), f"copy {words}")
            else:
                meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (ids[at],)).fetchone()[0])
                entry = next(x for x in meta["problems"] if x["key"] == "fhir:Condition/1")
                with dbm.transaction(self.db):
                    sync._apply_meta(self.db, pull, [(ids[at], "problems", entry["key"], {**entry, "name": f"copy {words}"})])
        return told

    def test_random_histories_are_left_alone_after_the_first_start(self):
        rnd, changed = random.Random(1022), []
        self.elsewhere()
        self.db.execute("PRAGMA synchronous=OFF")   # (a few hundred histories)
        for case in range(300):
            kind = ("events", "lists", "labs")[case % 3]
            self.db.execute("DELETE FROM imports WHERE connection_id=?", (self.conn,))
            self.db.execute("DELETE FROM activity")
            told = self.random_history(rnd, kind)
            self.merge()
            first = rows(self.db)
            self.merge()
            self.merge()
            if rows(self.db) != first:
                changed.append((case, kind, told))
        self.assertEqual((len(changed), changed[:3]), (0, []))

    # ---------------------------------------------------------------- an import holding two of one source's

    def says(self, kind, ids):
        """What the copies' records say now: [(which import's, what)], imports by their place in ids. A lab's, its rows'
        values and its results', which must agree."""
        at, rows_, results, out = {iid: n for n, iid in enumerate(ids)}, [], [], []
        for iid in ids:
            if not self.db.execute("SELECT 1 FROM imports WHERE id=?", (iid,)).fetchone():
                continue
            if kind == "lists":
                meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0])
                out += [(at[iid], int(x["name"].split()[-1])) for x in meta.get("problems") or [] if x["key"] == "fhir:Condition/1"]
                continue
            for e in self.db.execute("SELECT body, detail FROM events WHERE import_id=? ORDER BY id", (iid,)).fetchall():
                body = records._dec(e["body"])
                if kind == "events" and body["key"] == "fhir:Encounter/1":
                    out.append((at[iid], int(body["title"].split()[-1])))
                elif kind == "labs" and body["k"] == "labitem":
                    rows_ += [(at[iid], int(row[1])) for row in records._dec(e["detail"])["rows"]]
            results += [(at[iid], records._dec(r[0])[1]) for r in self.db.execute("SELECT body FROM results WHERE import_id=?", (iid,))]
        if kind == "labs":
            self.assertEqual(sorted(rows_), sorted(results), "a report's rows and its results say the same")
            return sorted(results)
        return sorted(out)

    def take_back(self, iid):
        """An import undone (history.undo's part here): what it changed put back, twice over the same, then its own gone."""
        with dbm.transaction(self.db):
            sync.unapply(self.db, iid)
        once = rows(self.db)
        with dbm.transaction(self.db):
            sync.unapply(self.db, iid)
        self.assertEqual(rows(self.db), once, "undone again, nothing")
        self.db.execute("DELETE FROM imports WHERE id=?", (iid,))

    def undone(self, kind, spec, order):
        """spec's imports merged, then those of order undone in turn. -> what the records say"""
        self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
        ids = self.imported(kind, *spec)
        self.merge()
        for i in order:
            self.take_back(ids[i])
        return self.says(kind, ids)

    def two_in_one(self, kind, again):
        """own 5; then an import holding two more of own's, again their values."""
        spec = [[(1, "", 5)], [(2, "", again[0]), (3, "", again[1])]]
        self.assertEqual(self.undone(kind, spec, []), [(0, again[1])])
        self.assertEqual(self.undone(kind, spec, [1]), [(0, 5)], "as before that import")
        spec = [[(1, "", 5)], [(2, "", again[0])], [(3, "", 7), (4, "", 8)]]
        self.assertEqual(self.undone(kind, spec, [1]), [(0, 8)], "an earlier import undone: the later one's still")
        self.assertEqual(self.undone(kind, spec, [1, 2]), [(0, 5)], "then the later one: as before both")
        self.assertEqual(self.undone(kind, spec, [2, 1]), [(0, 5)])

    def test_undoing_an_import_with_two_entries_of_one_source_puts_back_what_was_before(self):
        self.two_in_one("lists", (2, 2))

    def test_undoing_an_import_with_two_events_of_one_source_puts_back_what_was_before(self):
        self.two_in_one("events", (2, 2))

    def test_undoing_an_import_with_two_lab_results_of_one_source_puts_back_what_was_before(self):
        self.two_in_one("labs", (2, 3))   # (two of one value can't be told apart, and stay as they are)

    def joined_history(self, rnd, kind):
        """A few imports, most holding two or three copies of one source, now and then a pull that changed the last
        copy. -> (what was done, their ids, the copies [(number, source, import's place)], the pulled copy's number)"""
        theirs = [self.B] if rnd.random() < 0.8 else [self.B, self.C]
        count = rnd.randint(2, 4)
        first = rnd.randint(1, count)   # the first import holding another server's (count: none does)
        imports, copies, n = [], [], 0
        for at in range(count):
            held, one = [], rnd.random() < 0.7
            for i in range(rnd.choice((1, 2, 2, 3))):
                if i == 0 or not one:
                    other = at == first and not i or at > first and rnd.random() < 0.4
                    source = theirs if other else ["", self.OWN]
                n += 1
                held.append((n, rnd.choice(source)))
                copies.append((n, "" if held[-1][1] in ("", self.OWN) else held[-1][1], at))
            imports.append(held)
        ids = self.imported(kind, *imports, both=kind == "labs")
        pulled, told = None, [imports]
        if len(imports[-1]) == 1 and rnd.random() < 0.5:   # (of one alone in its import: a pull writes a list's first)
            pulled, pull = n, self.pull_import()
            told.append("then a pull changes the last")
            ids.append(pull)
            if kind == "events":
                self.update(pull, self.event_of(ids[-2]), f"copy {50 + n}")
            elif kind == "labs":
                self.change_one(pull, self.event_of(ids[-2]), {"Hemoglobin": 60 + n, "Platelets": 150 + n})
            else:
                meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (ids[-2],)).fetchone()[0])
                entry = next(x for x in meta["problems"] if x["key"] == "fhir:Condition/1")
                with dbm.transaction(self.db):
                    sync._apply_meta(self.db, pull, [(ids[-2], "problems", entry["key"], {**entry, "name": f"copy {50 + n}"})])
        return told, ids, copies, pulled

    def merged_groups(self, kind, copies, pulled, pull_at):
        """The rule, told apart from the code: [(its copies in order, whether they're one record now)]."""
        by = {}
        for c in copies:
            by.setdefault(c[1], []).append(c)
        written = lambda c: pull_at if c[0] == pulled else c[2]   # noqa: E731
        if len(by) == 2 and "" in by and max(map(written, by[""])) < min(c[2] for s, v in by.items() if s for c in v):
            by = {"": copies}
        groups, merged, gone = list(by.values()), [], set()
        while True:   # a list's entry is kept only where its import will hold no other of the key
            ready = next((g for g in groups if len(g) > 1 and g not in merged and (kind != "lists" or all(
                c in g or c[0] in gone for c in copies if c[2] == g[0][2]))), None)
            if not ready:
                return [(g, g in merged) for g in groups]
            merged.append(ready)
            gone |= {c[0] for c in ready[1:]}

    def expected(self, kind, groups, there, pulled, pull_there):
        """What the records say with the imports there: a merged record, in the kept copy's import, the latest of its
        copies there, or what the pull changed while that is there (a later change keeps its version, sync.unapply);
        the others each their own."""
        out = []
        for group, one in groups:
            held = [(c[2], c[0]) for c in group if c[2] in there]
            if one:
                last = pulled if pull_there and pulled in [c[0] for c in group] else held[-1][1] if held else None
                held = [(group[0][2], last)] if group[0][2] in there else []
            for at, n in held:
                changed = n == pulled and pull_there
                if kind == "labs":
                    out += [(at, (60 if changed else 10) + n), (at, (150 if changed else 100) + n)]
                else:
                    out.append((at, 50 + n if changed else n))
        return sorted(out)

    def test_random_histories_undone_say_what_they_said_before_each_import(self):
        rnd, wrong = random.Random(1021), []
        self.elsewhere()
        self.db.execute("PRAGMA synchronous=OFF")
        for case in range(240):
            kind = ("events", "lists", "labs")[case % 3]
            self.db.execute("DELETE FROM imports WHERE connection_id=?", (self.conn,))
            self.db.execute("DELETE FROM activity")
            told, ids, copies, pulled = self.joined_history(rnd, kind)
            count = len(told[0])
            groups = self.merged_groups(kind, copies, pulled, count)
            self.three_starts()
            kept_words = " ".join(json.dumps(records._dec(r[0])) for r in self.db.execute("SELECT previous FROM sync_changes"))
            order = list(range(len(ids)))[::-1]   # latest first
            if rnd.random() < 0.3:
                rnd.shuffle(order)
            there, pull_there, got = set(range(count)), pulled is not None, [self.says(kind, ids)]
            want = [self.expected(kind, groups, there, pulled, pull_there)]
            for i in order:
                self.take_back(ids[i])
                there.discard(i)
                pull_there = pull_there and i != count   # (the pull's import comes after the others)
                got.append(self.says(kind, ids))
                want.append(self.expected(kind, groups, there, pulled, pull_there))
            # removed only with an undo copy
            left, word = {n for _, n in got[0]}, (lambda n: f'"copy {n}"')
            if kind == "labs":
                left, word = {v - 10 for v in left}, (lambda n: f'"{10 + n}"')
            lost = [c[0] for c in copies if c[0] != pulled and c[0] not in left and word(c[0]) not in kept_words]
            self.assertEqual(lost, [], (case, kind, told))
            if got != want:
                wrong.append((case, kind, told, order, got, want))
        self.assertEqual((len(wrong), wrong[:2]), (0, []))

    def test_second_start_changes_nothing(self):
        self.copy(1)
        self.copy(2)
        _, c = self.pulled("fhir:#req-3|Encounter/9", "Another")
        self.damage(c)
        self.mark()
        os.makedirs(prof.profile_dir(self.pid), exist_ok=True)
        crypto.write_file(prof.data_path(self.pid), b"{ not json")
        first = start()
        before = rows(self.db)
        second = start()
        self.assertEqual(rows(self.db), before)
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})
        self.assertEqual(prof.repair_state(self.db), {"owed": False, "left": 1})
        for log in (first, second):
            self.assertNotIn("Another", log)
            self.assertNotIn("Visit 2", log)


class DamagedValues(unittest.TestCase):
    """One stored value that can't be opened stops no start: kept as it is, counted, tried again at every start."""
    setUpClass, setUp = Repairs.setUpClass, Repairs.setUp
    pulled, upload, row, keys = Repairs.pulled, Repairs.upload, Repairs.row, Repairs.keys
    LEFT, DONE = {"owed": False, "left": 1}, {"owed": False, "left": 0}
    NOTES = (cycle_tracking.OWED, cycle_tracking.REFUSALS, cycle_tracking.RESTORED)

    def lost_key(self):
        """(seal(text), put back): a key the key file lacks, and its line put after today's until the test ends."""
        now, other = crypto.keyring.load()[0], os.urandom(32)
        self.addCleanup(self.keys, now)
        return (lambda text: crypto.FIELD + base64.b64encode(crypto._seal(text.encode(), other)).decode(),
                lambda: self.keys(now, other))

    def opened(self):
        """A start's own first steps (main.lifespan): the key, the pepper, everything sealed with it."""
        atrest.check_key(self.db)
        atrest.load_pepper(self.db)
        atrest.seal_everything(self.db)

    def forget_notes(self):
        for name in self.NOTES:
            for k in (name, name + "_unread"):
                self.addCleanup(dbm.meta_set, self.db, k, None)

    # ---------------------------------------------------------------- values sealed with a key that is gone

    def test_one_record_whose_key_is_gone_is_left_until_the_key_is_back(self):
        seal, put_back = self.lost_key()
        (_, a), (_, b) = self.pulled("fhir:Encounter/1", "Visit"), self.pulled("fhir:Encounter/2", "Another")
        self.db.execute("UPDATE events SET body=?, detail=? WHERE id=?",
                        (seal(json.dumps({"title": "Kept", "k": "visit", "key": "fhir:Encounter/1"})), seal("{}"), a))
        self.db.execute("UPDATE events SET body=? WHERE id=?", (crypto.dec(self.row(b)[3]), b))   # plain, after it
        before = self.row(a)
        for _ in range(2):
            log = start()
            self.assertEqual(self.row(a), before)
            self.assertEqual(atrest.repair_state(self.db), self.LEFT)
            self.assertNotIn("Another", log)
        self.assertTrue(self.row(b)[3].startswith(crypto.FIELD), "the ones after it are sealed")
        put_back()
        start()
        self.assertEqual(atrest.repair_state(self.db), self.DONE)
        self.assertEqual(records._dec(self.row(a)[3])["title"], "Kept")
        self.assertEqual(crypto.field_key_id(self.row(a)[3]), crypto.current_key_id())

    def test_a_file_whose_key_is_gone_is_left(self):
        _, path = self.upload()
        gone = b"SGE1none" + bytes(60)
        with open(path, "wb") as f:
            f.write(gone)
        start()
        with open(path, "rb") as f:
            self.assertEqual(f.read(), gone)
        self.assertEqual(atrest.repair_state(self.db), self.LEFT)

    def test_a_key_missing_from_the_key_file_still_stops_the_start(self):
        seal, put_back = self.lost_key()
        ids = [self.pulled(f"fhir:Encounter/{n}", f"Visit {n}")[1] for n in (1, 2)]
        for i in ids:
            self.db.execute("UPDATE events SET body=? WHERE id=?", (seal('{"title": "Kept", "k": "visit"}'), i))
        before = rows(self.db)["events"]
        with self.assertRaises(SystemExit) as e:
            self.opened()
        self.assertIn("isn't in the key file", str(e.exception))
        self.assertEqual(rows(self.db)["events"], before)
        put_back()
        start()
        self.assertEqual(atrest.repair_state(self.db), self.DONE)

    def test_another_key_file_still_stops_the_start(self):
        now = crypto.keyring.load()[0]
        self.addCleanup(self.keys, now)
        self.pulled("fhir:Encounter/1", "Visit")
        self.db.execute("DELETE FROM documents")
        pepper = dbm.meta_get(self.db, "pepper")
        self.addCleanup(dbm.meta_set, self.db, "pepper", pepper)
        for kept in (pepper, None):   # None: as before there was one, when one record is all there is to tell by
            dbm.meta_set(self.db, "pepper", kept)
            self.keys(os.urandom(32))
            before = rows(self.db)
            with self.assertRaises(SystemExit) as e:
                self.opened()
            self.assertIn("isn't the one", str(e.exception))
            self.assertEqual(rows(self.db), before)

    def test_a_damaged_document_path_stops_no_start_and_no_file_is_removed(self):
        up, path = self.upload()
        dbm.meta_set(self.db, cycle_tracking.STRIPPED, "9999:9999")
        self.db.execute("UPDATE uploads SET created=1 WHERE id=?", (up,))   # nothing holds it: swept, were the path read
        loose = os.path.join(prof.imported_dir(self.pid), "999", "data.json")
        os.makedirs(os.path.dirname(loose))
        crypto.write_file(loose, b"{}")
        for bad in (crypto.FIELD + "abc", crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode()):
            self.db.execute("DELETE FROM documents")
            self.db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('d', ?, ?, 'pdf')", (self.pid, bad))
            start()
            self.assertEqual(self.db.execute("SELECT path FROM documents").fetchone()[0], bad)
            self.assertTrue(os.path.isfile(path) and os.path.isfile(loose))
        self.db.execute("DELETE FROM documents")
        start()
        self.assertFalse(os.path.isfile(path) or os.path.isfile(loose))

    # ---------------------------------------------------------------- one repair's unreadable row

    def test_a_key_hash_not_worked_out_for_an_unreadable_row(self):
        (_, a), (_, b) = self.pulled("fhir:Encounter/1", "Visit"), self.pulled("fhir:Encounter/2", "Another")
        was = self.row(a)[3]
        for bad in (DAMAGED, crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode(), crypto.enc("[1]")):
            self.db.execute("UPDATE events SET key_hash=NULL")
            self.db.execute("UPDATE events SET body=? WHERE id=?", (bad, a))
            self.assertEqual(records.repair_state(self.db)["owed"], bad == DAMAGED)
            for n in (1, 0):
                self.assertEqual(records.backfill_key_hashes(self.db), n)
            got = dict(self.db.execute("SELECT id, key_hash FROM events").fetchall())
            self.assertIsNone(got[a])
            self.assertEqual(got[b], records.key_hashes(self.db, ["fhir:Encounter/2"])["fhir:Encounter/2"])
            start()
            self.assertEqual(records.repair_state(self.db), self.LEFT)
        self.db.execute("UPDATE events SET body=? WHERE id=?", (was, a))
        start()
        self.assertEqual(records.repair_state(self.db), self.DONE)
        self.assertTrue(self.db.execute("SELECT key_hash FROM events WHERE id=?", (a,)).fetchone()[0])

    def exported(self):
        """An upload of Sanguity's own export, as an older version kept it."""
        up = uploads.create(self.db, self.pid, None)
        for name, body in (("README.txt", b"Sanguity export: x"), ("data.json", b"{}"), ("activity.json", b"[]"),
                           ("cycle/cycle.json", b"{}")):
            uploads.add_file(self.db, self.pid, up, name, io.BytesIO(body))
        uploads.finish(self.db, self.pid, up, unzip=False)
        return up

    def manifest(self, up):
        return self.db.execute("SELECT manifest FROM uploads WHERE id=?", (up,)).fetchone()[0]

    def test_a_damaged_list_of_files_is_left_and_the_other_uploads_are_done(self):
        bad, good = self.exported(), self.exported()
        was = self.manifest(bad)
        damaged = crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode()
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (damaged, bad))
        self.assertEqual(export.repair_state(self.db), {"owed": True, "left": 0})
        for _ in range(2):
            start()
            self.assertEqual(self.manifest(bad), damaged)
            self.assertEqual(export.repair_state(self.db), self.LEFT)
            self.assertEqual(sorted(uploads.manifest(self.db, self.pid, good)), ["README.txt", "data.json"])
        with self.assertRaises(crypto.KeyError_):   # never handed out as if it were done
            export.plan(self.db, self.pid)
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (was, bad))
        start()
        self.assertEqual(export.repair_state(self.db), self.DONE)
        self.assertEqual(sorted(uploads.manifest(self.db, self.pid, bad)), ["README.txt", "data.json"])

    def test_a_deletion_isnt_done_while_an_uploads_list_cant_be_read(self):
        self.forget_notes()
        up = self.exported()
        with dbm.transaction(self.db):
            cycle_tracking.delete_all(self.db, self.pid, None)
        was = self.manifest(up)
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (crypto.FIELD + "abc", up))
        start()
        self.assertTrue(cycle_tracking.owed(self.db, self.pid))
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (was, up))
        start()
        self.assertFalse(cycle_tracking.owed(self.db, self.pid))
        self.assertNotIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, up))

    def test_an_unreadable_saved_match_keeps_the_mark(self):
        self.addCleanup(self.db.execute, "DELETE FROM labmaps")
        self.addCleanup(dbm.meta_set, self.db, labmap.SCOPE_OLD, None)
        good = crypto.enc(json.dumps({"name": "Fictional test", "unit": "mg", "loinc": None}))
        for lookup, source in (("a", DAMAGED), ("b", good)):
            self.db.execute("INSERT INTO labmaps(lookup, importer, source, created, created_name, profile_id) VALUES(?, 'x', ?, 0, '', ?)",
                            (lookup, source, self.pid))
        dbm.meta_set(self.db, labmap.SCOPE_OLD, "1")
        self.assertEqual([labmap.scope_old(self.db) for _ in range(2)], [1, 0])
        self.assertEqual(labmap.repair_state(self.db), self.LEFT)
        self.db.execute("UPDATE labmaps SET source=? WHERE lookup='a'",
                        (crypto.enc(json.dumps({"name": "Another test", "unit": None, "loinc": None})),))
        self.assertEqual(labmap.scope_old(self.db), 1)
        self.assertEqual(labmap.repair_state(self.db), self.DONE)
        self.assertIsNone(dbm.meta_get(self.db, labmap.SCOPE_OLD))

    def test_milestones_that_cant_be_read_are_never_written_over(self):
        self.pulled("fhir:Encounter/1", "Visit", milestones=[{"date": "2026-02-01", "label": "Surgery"}])
        for bad in (crypto.FIELD + "abc", crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode()):
            self.db.execute("DELETE FROM settings WHERE profile_id=?", (self.pid,))
            for key in ("milestones", "_watch.receiver"):
                self.db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES(?, ?, ?, 0)", (key, self.pid, bad))
            dbm.meta_set(self.db, milestones.MIGRATED, None)
            start()
            self.assertEqual({r[0] for r in self.db.execute("SELECT sealed FROM settings WHERE profile_id=?", (self.pid,))}, {bad})

    # ---------------------------------------------------------------- cycle tracking's notes and setting

    def receiver_says(self, purged):
        path = cycle_tracking.path(self.db, self.pid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps({"on": False, "purged": purged, "purged_at": 1, "records": []}).encode())

    def ask(self):
        """A deletion asked for, which the receiver says it has done: its token."""
        with dbm.transaction(self.db):
            cycle_tracking.delete_all(self.db, self.pid, None)
        token = cycle_tracking.setting(self.db, self.pid)["purge"]
        self.receiver_says(token)
        return token

    def deletion(self):
        return cycle_tracking.status(self.db, self.pid, "owner")["deletion"]

    def test_an_unreadable_note_owes_the_deletion_again(self):
        """Up to what there was when it was asked: what was recorded since stays, and it's said to be done once it is."""
        seal, put_back = self.lost_key()
        for name in (cycle_tracking.OWED, cycle_tracking.RESTORED):
            with self.subTest(name):
                self.forget_notes()
                for k in self.NOTES:
                    dbm.meta_set(self.db, k, None)
                    dbm.meta_set(self.db, k + "_unread", None)
                self.db.execute("DELETE FROM settings WHERE profile_id=?", (self.pid,))
                with dbm.transaction(self.db):
                    cycle_tracking.turn(self.db, self.pid, True, None)
                (old, new), kept = [self.exported(), self.exported()], [self.pulled(f"fhir:Encounter/{n}", "V")[0] for n in (1, 2)]
                for iid in kept:
                    cycle_tracking.save_imported(self.db, self.pid, iid, [{"kind": "flow", "day": "2026-05-01", "value": "medium", "app": "x"}])
                self.ask()
                asked = cycle_tracking.setting(self.db, self.pid)["purge_at"]
                for table, col, i in (("uploads", "created", new), ("imports", "at", kept[1])):
                    self.db.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (asked + 60, i))
                dbm.meta_set(self.db, cycle_tracking.OWED, None)
                note = seal(json.dumps({str(self.pid): [0, 0, 0]} if name == cycle_tracking.OWED else [self.pid]))
                dbm.meta_set(self.db, name, note)
                self.assertEqual((self.deletion()["done"], self.deletion()["uploads_left"]), (None, True))
                self.assertEqual(cycle_tracking.forget_done(self.db), 0)
                with mock.patch.object(cycle_tracking, "strip_uploads", side_effect=cycle_tracking.NotRewritten(["OSError"])):   # weakened: no room, once
                    quiet(cycle_tracking.restored, self.db)
                self.assertIsNone(self.deletion()["done"], "not before it is")
                start()
                self.assertEqual((self.deletion()["done"], self.deletion()["uploads_left"]), (1, False))
                self.assertNotIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, old))
                self.assertIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, new))
                self.assertEqual([os.path.isfile(cycle_tracking.imported_path(self.pid, i)) for i in kept], [False, True])
                self.assertEqual(json.loads(dbm.meta_get(self.db, name + "_unread")), [note])
                self.assertEqual(cycle_tracking.repair_state(self.db), self.LEFT)
                before = rows(self.db)
                start()
                self.assertEqual(rows(self.db), before)
        put_back()   # the restore's own note, readable late: still nothing recorded since goes
        start()
        self.assertEqual(cycle_tracking.repair_state(self.db), self.DONE)
        self.assertEqual([dbm.meta_get(self.db, k + x) for k in self.NOTES for x in ("", "_unread")], [None] * 6)
        self.assertIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, new))

    def test_a_deletion_waits_while_its_profiles_setting_cant_be_read(self):
        self.forget_notes()
        self.ask()
        was = self.db.execute("SELECT sealed FROM settings WHERE key='_cycle'").fetchone()[0]
        up = self.exported()
        for note in (crypto.enc(json.dumps([self.pid])), crypto.FIELD + "abc"):   # the restore's, read or not
            self.db.execute("UPDATE settings SET sealed=? WHERE key='_cycle'", (crypto.FIELD + "abc",))
            dbm.meta_set(self.db, cycle_tracking.OWED, None)
            dbm.meta_set(self.db, cycle_tracking.RESTORED, note)
            for _ in range(2):
                start()
                self.assertEqual(json.loads(crypto.dec(dbm.meta_get(self.db, cycle_tracking.RESTORED))), [self.pid])
            self.db.execute("UPDATE settings SET sealed=? WHERE key='_cycle'", (was,))
            self.assertIsNone(self.deletion()["done"])
        self.assertIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, up))
        start()
        self.assertNotIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, up))
        self.assertIsNone(dbm.meta_get(self.db, cycle_tracking.RESTORED))

    AT = dbm.now() - 1000   # (an upload no import used goes after days)

    def tracked(self, **setting):
        """The profile's setting as given (none: no row), and an import's cycle records and an upload made at AT + 50
        and at AT + 150: [(import, upload), (import, upload)]."""
        with dbm.transaction(self.db):
            cycle_tracking._store(self.db, self.pid, {"on": True}, None)
        out = []
        for at in (self.AT + 50, self.AT + 150):
            iid, up = self.pulled(f"fhir:Encounter/{at}", "V")[0], self.exported()
            cycle_tracking.save_imported(self.db, self.pid, iid, [{"kind": "flow", "day": "2026-05-01", "value": "medium", "app": "x"}])
            self.db.execute("UPDATE imports SET at=? WHERE id=?", (at, iid))
            self.db.execute("UPDATE uploads SET created=? WHERE id=?", (at, up))
            out.append((iid, up))
        if setting:
            cycle_tracking._store(self.db, self.pid, setting, None)
        else:
            self.db.execute("DELETE FROM settings WHERE profile_id=?", (self.pid,))
        return out

    def kept(self, items):
        return [(os.path.isfile(cycle_tracking.imported_path(self.pid, i)), "cycle/cycle.json" in uploads.manifest(self.db, self.pid, u))
                for i, u in items]

    def test_a_restores_deletion_goes_up_to_the_later_of_turned_on_and_asked(self):
        self.forget_notes()
        for said in ({"since": self.AT, "purge": "x", "purge_at": self.AT + 100}, {"since": self.AT + 100}):   # asked after; never asked
            with self.subTest(said):
                items = self.tracked(on=True, **said)
                dbm.meta_set(self.db, cycle_tracking.RESTORED, crypto.enc(json.dumps([self.pid])))
                start()
                self.assertEqual(self.kept(items), [(False, False), (True, True)])

    def test_a_damaged_restores_note_reaches_a_profile_whose_setting_is_forgotten(self):
        """Tracking off and its row gone (forget_done): only the note said a restore brought its records back."""
        self.forget_notes()
        off = self.pid, self.tracked()
        self.pid = prof.create_profile(self.db, "Bea (fictional)")
        on = self.pid, self.tracked(on=True, since=self.AT)
        self.pid = prof.create_profile(self.db, "Cam (fictional)")
        unset = self.pid, self.tracked(on=True, since=self.AT)
        self.db.execute("UPDATE settings SET sealed=? WHERE key='_cycle' AND profile_id=?", (crypto.FIELD + "abc", self.pid))
        dbm.meta_set(self.db, cycle_tracking.RESTORED, crypto.FIELD + "abc")
        start()
        for (self.pid, items), stays in ((off, False), (on, True), (unset, True)):
            self.assertEqual(self.kept(items), [(stays, stays)] * 2)
        self.assertEqual(cycle_tracking._owed(self.db), {})
        self.assertEqual(cycle_tracking._brought_back(self.db), {unset[0]})

    def test_a_deletion_held_by_an_unreadable_list_says_so_until_the_upload_is_removed(self):
        self.forget_notes()
        with dbm.transaction(self.db):
            cycle_tracking.turn(self.db, self.pid, True, None)   # (off, its row would go once it's done)
        up = self.exported()
        with dbm.transaction(self.db):
            cycle_tracking.delete_all(self.db, self.pid, None)
        self.receiver_says(cycle_tracking.setting(self.db, self.pid)["purge"])
        self.assertEqual((self.deletion()["uploads_left"], self.deletion()["unlisted"]), (True, False))
        later = self.exported()
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (crypto.FIELD + "abc", later))
        self.assertFalse(self.deletion()["unlisted"], "not one the deletion covers")
        self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (crypto.FIELD + "abc", up))
        start()
        self.assertEqual((self.deletion()["done"], self.deletion()["uploads_left"], self.deletion()["unlisted"]), (None, True, True))
        uploads.discard(self.db, self.pid, up, asked=True)
        start()
        self.assertEqual((self.deletion()["done"], self.deletion()["uploads_left"], self.deletion()["unlisted"]), (1, False, False))

    def test_the_notes_count_towards_a_key_missing_from_the_key_file(self):
        self.forget_notes()
        seal, _ = self.lost_key()
        dbm.meta_set(self.db, cycle_tracking.OWED, seal("{}"))
        dbm.meta_set(self.db, cycle_tracking.REFUSALS, seal("{}"))
        self.opened()   # the notes alone: one thing
        _, a = self.pulled("fhir:Encounter/1", "Visit")
        self.db.execute("UPDATE events SET body=? WHERE id=?", (seal("{}"), a))
        with self.assertRaises(SystemExit):
            self.opened()

    # ---------------------------------------------------------------- pages and exports

    def signed_in(self):
        self.addCleanup(self.db.execute, "DELETE FROM users WHERE username='ada'")
        uid = accounts.create(self.db, "ada", password="a long password here")[0]
        self.pid = prof.create_profile(self.db, "Cam (fictional)", owner_id=uid)
        c = TestClient(main.app, base_url="http://testserver", raise_server_exceptions=False)
        self.assertEqual(c.post("/api/login", json={"username": "ada", "password": "a long password here"},
                                headers={"X-Sanguity": "1"}).status_code, 200)
        c.headers["X-Sanguity"] = "1"
        return c

    def test_an_unreadable_setting_is_refused_in_words_and_never_written_over(self):
        c, p = self.signed_in(), f"/api/profiles/{self.pid}"
        for bad in (crypto.FIELD + "abc", crypto.enc("not json"), crypto.enc("[1]"),
                    crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode()):
            self.db.execute("DELETE FROM settings WHERE key='_cycle'")
            self.db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_cycle', ?, ?, 0)", (self.pid, bad))
            self.assertRaises(crypto.KeyError_, cycle_tracking.setting, self.db, self.pid)
            with mock.patch.object(watch_keys, "ready", return_value=True):   # weakened: no receiver's folder here
                got = [c.get(p + "/cycle"), c.put(p + "/cycle", json={"on": True}), c.put(p + "/cycle", json={"on": False}),
                       c.post(p + "/cycle/delete")]
            for r in got:
                self.assertEqual((r.status_code, r.json()["detail"]), (409, "The cycle records aren't available to you here."))
            r = c.get(p + "/summary")
            self.assertEqual((r.status_code, "cycle" in [x["id"] for x in r.json()["sections"]]), (200, False))
            self.assertEqual(self.db.execute("SELECT sealed FROM settings WHERE key='_cycle'").fetchone()[0], bad)

    HEALTH = (b'<?xml version="1.0"?>\n<HealthData>\n <Record type="HKCategoryTypeIdentifierSexualActivity"/>\n'
              b' <Record type="HKCategoryTypeIdentifierMenstrualFlow"/>\n</HealthData>\n')

    def test_an_upload_while_the_setting_cant_be_read(self):
        """Never kept with sexual activity, nor stripped of cycle records as if tracking were off; noted for a start that
        can read it, and no lack of room blamed."""
        self.forget_notes()
        c, p = self.signed_in(), f"/api/profiles/{self.pid}"
        self.db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_cycle', ?, ?, 0)", (self.pid, crypto.FIELD + "abc"))
        up = c.post(p + "/uploads").json()["id"]
        c.put(f"{p}/uploads/{up}/files", params={"path": "export.xml"}, content=self.HEALTH)
        self.assertEqual(c.post(f"{p}/uploads/{up}/finish").status_code, 200)
        path = uploads.stored_files(self.db, self.pid)[0][2]

        def held():
            data = crypto.read_file(path)
            return b"SexualActivity" in data, b"MenstrualFlow" in data
        self.assertEqual(held(), (False, True))
        crypto.write_file(path, self.HEALTH)   # and one an older version kept
        dbm.meta_set(self.db, cycle_tracking.STRIPPED, None)
        log = start()
        self.assertEqual(held(), (False, True))
        self.assertIn("UnreadableSetting", log)
        self.assertNotIn("room", log)
        self.db.execute("DELETE FROM settings WHERE key='_cycle'")   # read again: off
        start()
        self.assertEqual(held(), (False, False))
        self.assertEqual(cycle_tracking.repair_state(self.db), self.DONE)

    def folder_of(self, readme):
        up = uploads.create(self.db, self.pid, None)
        for name, body in (("a/data.json", b"{}"), ("a/activity.json", b"[1]"), ("a/cycle/cycle.json", b"[2]"),
                           ("a/prep/only-me.json", b"[3]"), ("a/notes.txt", b"hello")) + ((("a/README.txt", readme),) if readme else ()):
            uploads.add_file(self.db, self.pid, up, name, io.BytesIO(body))
        uploads.finish(self.db, self.pid, up, unzip=False)
        return up, {rel: path for u, rel, path in uploads.stored_files(self.db, self.pid) if u == up}

    def test_a_folder_that_may_be_an_export_hands_out_nothing_private(self):
        def named(p):
            out = b""
            try:
                for piece in export.stream(p, "ada"):
                    out += piece
            except crypto.KeyError_:
                pass
            return out
        for case in ("missing", "damaged", "gone"):
            with self.subTest(case):
                self.db.execute("DELETE FROM uploads")
                up, files = self.folder_of(None if case == "missing" else b"Sanguity export: x")
                if case == "damaged":
                    with open(files["a/README.txt"], "r+b") as f:
                        f.seek(25)
                        f.write(b"XXXX")
                elif case == "gone":
                    os.remove(files["a/README.txt"])
                out = named(export.plan(self.db, self.pid))
                self.assertIn(b"a/notes.txt", out)
                # (activity.json with no README.txt listed is the person's own: tests/test_export.py has it handed out)
                for private in ("cycle/cycle.json", "prep/only-me.json") + (() if case == "missing" else ("activity.json",)):
                    self.assertNotIn(f"uploads/{up}/a/{private}".encode(), out)
        self.db.execute("DELETE FROM uploads")   # its README.txt says it's something else: handed out whole
        up, _ = self.folder_of(b"My own notes")
        self.assertIn(f"uploads/{up}/a/activity.json".encode(), named(export.plan(self.db, self.pid)))

    def test_an_unreadable_list_of_files_hides_no_import_and_can_be_undone(self):
        uid = accounts.create(self.db, "ada", password="a long password here")[0]
        self.addCleanup(self.db.execute, "DELETE FROM users WHERE username='ada'")
        for bad in (crypto.FIELD + "abc", crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode()):
            up, (iid, _) = self.exported(), self.pulled("fhir:Encounter/1", "Visit")
            self.db.execute("UPDATE imports SET connection_id=NULL WHERE id=?", (iid,))
            self.db.execute("INSERT INTO jobs(profile_id, upload_id, state, import_id, created) VALUES(?, ?, 'done', ?, 0)", (self.pid, up, iid))
            self.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (bad, up))
            [entry] = [e for e in history.entries(self.db, self.pid) if e["id"] == iid]
            self.assertEqual(entry["files"], [])
            history.undo(self.db, self.pid, iid, {"id": uid, "username": "ada"})
            self.assertEqual(self.db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()[0], "discarded")

    def test_a_note_set_aside_is_read_again_once_its_key_is_back(self):
        self.forget_notes()
        seal, put_back = self.lost_key()
        other = prof.create_profile(self.db, "Bea (fictional)")
        dbm.meta_set(self.db, cycle_tracking.OWED, seal(json.dumps({str(other): [1, 2, 3], str(self.pid): [1, 1, 1]})))
        dbm.meta_set(self.db, cycle_tracking.REFUSALS, seal('{"s1": 3, "s2": 1}'))
        cycle_tracking._set_owed(self.db, {self.pid: (9, 9, 9)})
        cycle_tracking._set_refusals(self.db, {"s2": 2})
        atrest.seal_everything(self.db)
        self.assertEqual(cycle_tracking._owed(self.db), {self.pid: (9, 9, 9)})
        put_back()
        atrest.seal_everything(self.db)   # (as server.manage reencrypt does, before the older line goes)
        self.assertEqual(cycle_tracking._owed(self.db), {self.pid: (9, 9, 9), other: (1, 2, 3)})
        self.assertEqual(cycle_tracking._refusals(self.db), {"s1": 3, "s2": 2})
        self.assertIsNone(dbm.meta_get(self.db, cycle_tracking.OWED + "_unread"))

    def test_an_unreadable_tracking_setting_isnt_taken_as_off(self):
        """Taken as off, its row would go, its uploads lose their cycle records and the receiver delete its own."""
        keys_file = os.path.join(TMP, "watch-keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(keys_file), exist_ok=True)
        patch = mock.patch.object(config, "WATCH_KEYS", keys_file)   # weakened: the receiver's folder, in the test's own
        patch.start()
        self.addCleanup(patch.stop)
        with dbm.transaction(self.db):
            cycle_tracking.turn(self.db, self.pid, True, None)
        up, (health, path) = self.exported(), self.upload()
        slot = watch_keys._slot_for(self.db, self.pid)
        watch_keys.publish(self.db)
        for bad in (crypto.FIELD + "abc", crypto.FIELD + base64.b64encode(crypto.current_key_id() + bytes(40)).decode()):
            for there in (True, False):
                if not there:
                    os.remove(keys_file)
                self.db.execute("UPDATE settings SET sealed=? WHERE key='_cycle'", (bad,))
                start()
                self.assertEqual(self.db.execute("SELECT sealed FROM settings WHERE key='_cycle'").fetchone()[0], bad)
                self.assertIn("cycle/cycle.json", uploads.manifest(self.db, self.pid, up))
                self.assertNotIn(b"SexualActivity", crypto.read_file(path), "never kept, whatever the setting")
                self.assertEqual(json.loads(crypto.read_file(keys_file))["cycle"], [slot])
                self.assertEqual(export.repair_state(self.db), self.LEFT)
                self.assertEqual(cycle_tracking.repair_state(self.db), {"owed": False, "left": 3})   # it, and both uploads


class UndoingAfterAMerge(unittest.TestCase):
    """Undoing an import or a pull once copies were merged says what was there before it, and changes only the record of
    the server it came from."""
    serial, OWN, B, C, ROWS = Repairs.serial, Repairs.OWN, Repairs.B, Repairs.C, Repairs.ROWS
    setUpClass = Repairs.__dict__["setUpClass"]
    (setUp, imported, merge, says, take_back, pull_import, update, update_entry, lab, change_one, elsewhere, damage,
     event_of) = (Repairs.setUp, Repairs.imported, Repairs.merge, Repairs.says, Repairs.take_back, Repairs.pull_import,
                  Repairs.update, Repairs.update_entry, Repairs.lab, Repairs.change_one, Repairs.elsewhere,
                  Repairs.damage, Repairs.event_of)
    T = "2025-03-04T09:00:00"

    def pull(self, kind, words, server="", both=False):
        """A real pull's update in place, saying words (a lab's: the value) and naming server: its import's id."""
        iid, ver = self.pull_import(), {"ver": {"server": server}} if server else {}
        with dbm.transaction(self.db):
            if kind == "events":
                e = {"id": "v", "t": self.T, "k": "visit", "title": f"copy {words}", "key": "fhir:Encounter/1", **ver}
                sync._update_in_place(self.db, self.pid, iid, [e], {}, {}, cid=self.conn, base=self.OWN)
            elif kind == "lists":
                delta = {"problems": [{"name": f"copy {words}", "key": "fhir:Condition/1", **ver}]}
                sync._apply_meta(self.db, iid, sync._meta_changes(self.db, self.pid, delta, self.OWN))
            else:
                e = {"id": "li", "t": self.T, "k": "labitem", "title": "CBC", "hidden": True,
                     "key": "fhir:DiagnosticReport/rep", **ver}
                values = {"Hemoglobin": words, **({"Platelets": 100 + words} if both else {})}
                d = {"type": "result", "order": "CBC", "keys": [self.ROWS[n][1] for n in values],
                     "rows": [[n, str(v), self.ROWS[n][0], "", ""] for n, v in values.items()]}
                sync._update_in_place(self.db, self.pid, iid, [e], {"li": d}, {}, cid=self.conn, base=self.OWN)
                self.pull_results(iid, values)
        return iid

    def pull_results(self, iid, values):
        """The results of each lab event pull iid changed, updated with what each was kept (preview.update): a row's is
        the one of its import that said what the row did, each result one row's. One saying the same is left."""
        taken = set()
        for c in self.db.execute("SELECT id, event_id, previous FROM sync_changes WHERE import_id=?", (iid,)).fetchall():
            p, was = records._dec(c["previous"]), []
            of = self.db.execute("""SELECT r.id, r.body, s.body AS series FROM results r JOIN series s ON s.id = r.series_id
                                    JOIN events e ON e.import_id = r.import_id WHERE e.id=? ORDER BY r.id""", (c["event_id"],)).fetchall()
            for row in p["detail"]["rows"]:
                r = next((r for r in of if r["id"] not in taken and records._dec(r["series"])["name"] == row[0]
                          and records._dec(r["body"])[5] == row[1]), None)
                if r is None or row[0] not in values:
                    continue
                taken.add(r["id"])
                point, v = records._dec(r["body"]), values[row[0]]
                if row[1] == str(v):
                    continue   # one that says the same is left, and not among what was kept
                was.append([r["id"], point])
                self.db.execute("UPDATE results SET body=? WHERE id=?", (records._enc([point[0], v, None, None, "", str(v)]), r["id"]))
            self.db.execute("UPDATE sync_changes SET previous=? WHERE id=?", (records._enc({**p, "results": was}), c["id"]))

    def fresh(self):
        self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
        self.db.execute("DELETE FROM activity")

    def built(self, kind, steps):
        """steps done, each ("import", [(number, server, value)]) or ("pull", value[, server]): their imports' ids."""
        self.fresh()
        ids = []
        for step in steps:
            ids += self.imported(kind, step[1]) if step[0] == "import" else [self.pull(kind, *step[1:])]
        return ids

    def undo_in_turn(self, kind, ids, order):
        said = [self.says(kind, ids)]
        for i in order:
            self.take_back(ids[i])
            said.append(self.says(kind, ids))
        return said

    @staticmethod
    def own(value, n):
        return ("import", [(n, "", value)])

    # ---------------------------------------------------------------- two servers' entries in one import

    def entries_in(self, iid):
        return [x["name"] for x in records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0])["problems"]
                if x["key"] == "fhir:Condition/1"]

    def test_a_pull_changes_the_entry_of_its_own_server_and_its_undo_only_that(self):
        for order, server, after in (([(1, "", 1), (2, self.B, 2)], self.B, ["copy 1", "copy 5"]),
                                     ([(1, self.B, 1), (2, "", 2)], self.B, ["copy 5", "copy 2"]),
                                     ([(1, self.B, 1), (2, "", 2)], "", ["copy 1", "copy 5"])):
            with self.subTest(order=order, pulled=server):
                self.fresh()
                iid, = self.imported("lists", order)
                before = self.entries_in(iid)
                pull = self.pull("lists", 5, server)
                self.assertEqual(self.entries_in(iid), after)
                self.take_back(pull)
                self.assertEqual(self.entries_in(iid), before)

    def test_each_servers_changes_in_one_import_are_undone_apart(self):
        for undone in ((0, 1), (1, 0)):
            with self.subTest(undone=undone):
                self.fresh()
                iid, = self.imported("lists", [(1, self.B, 1), (2, "", 2)])
                pulls = [self.pull("lists", 5), self.pull("lists", 7, self.B), self.pull("lists", 6)]
                self.assertEqual(self.entries_in(iid), ["copy 7", "copy 6"])
                self.take_back(pulls[undone[0]])
                self.assertEqual(self.entries_in(iid), ["copy 7", "copy 6"] if undone[0] == 0 else ["copy 1", "copy 6"])
                self.take_back(pulls[undone[1]])
                self.assertEqual(self.entries_in(iid), ["copy 1", "copy 6"])
                self.take_back(pulls[2])
                self.assertEqual(self.entries_in(iid), ["copy 1", "copy 2"])

    def test_a_change_an_earlier_release_kept_goes_back_into_the_first_entry_alone(self):
        iid, = self.imported("lists", [(1, "", 1), (2, self.B, 2)])
        pull = self.pull_import()
        self.update_entry_named(pull, iid, "copy 5")
        self.take_back(pull)
        self.assertEqual(self.entries_in(iid), ["copy 1", "copy 2"])

    def update_entry_named(self, pull, iid, name):
        """A pull's change of the import's first entry of the key, as it was kept before it said whose."""
        meta = records._dec(self.db.execute("SELECT meta FROM imports WHERE id=?", (iid,)).fetchone()[0])
        x = next(x for x in meta["problems"] if x["key"] == "fhir:Condition/1")
        self.db.execute("INSERT INTO sync_changes(import_id, meta_import, previous) VALUES(?, ?, ?)",
                        (pull, iid, records._enc({"path": "problems", "key": x["key"], "entry": dict(x)})))
        x["name"] = name
        self.db.execute("UPDATE imports SET meta=? WHERE id=?", (records._enc(meta), iid))

    def test_a_second_entrys_change_stays_its_own_when_copies_are_merged(self):
        one, two = self.imported("lists", [(1, self.B, 1)], [(2, "", 2), (3, self.B, 3)])
        pull = self.pull("lists", 5, self.B)
        self.merge()
        self.assertEqual(self.says("lists", [one, two]), [(0, 5), (1, 2)])
        self.take_back(pull)
        self.assertEqual(self.says("lists", [one, two]), [(0, 3), (1, 2)])

    # ---------------------------------------------------------------- a pull naming b over the person's own copy

    def test_a_copy_a_pull_named_another_servers_is_still_its_own_record_after_undo(self):
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind):
                ids = self.built(kind, [("import", [(1, self.B, 1)]), ("import", [(2, "", 2)]), ("pull", 5, self.B)])
                self.merge()
                self.take_back(ids[2])
                self.assertEqual(self.says(kind, ids), [(0, 1), (1, 2)])

    def test_an_own_copy_from_before_another_servers_is_merged_though_a_pull_named_it_since(self):
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind):
                ids = self.built(kind, [self.own(1, 1), ("import", [(2, self.B, 2)]), ("pull", 5, self.B)])
                self.merge()
                self.assertEqual(self.says(kind, ids), [(0, 5)])
                self.take_back(ids[2])
                self.assertEqual(self.says(kind, ids), [(0, 2)])
                self.take_back(ids[1])
                self.assertEqual(self.says(kind, ids), [(0, 1)])

    # ---------------------------------------------------------------- pulls over copies not yet merged

    def assert_undone(self, steps, order, values):
        """Merged, then each of order undone in turn: the one record left says values."""
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind, undone=order):
                ids = self.built(kind, steps)
                self.merge()
                self.assertEqual(self.undo_in_turn(kind, ids, order), [[(0, v)] for v in values])

    def test_undoing_a_pull_over_three_copies_then_the_last_import(self):
        steps = [self.own(6, 1), self.own(4, 2), self.own(2, 3), ("pull", 5)]
        self.assert_undone(steps, [3, 2, 1], [5, 2, 4, 6])
        self.assert_undone([*steps[:3], self.own(8, 4), ("pull", 5)], [4, 3, 2, 1], [5, 8, 2, 4, 6])

    def test_undoing_after_a_pull_between_two_copies(self):
        steps = [self.own(6, 1), self.own(4, 2), ("pull", 5), self.own(2, 3)]
        self.assert_undone(steps, [2, 3, 1], [2, 2, 4, 6])
        self.assert_undone(steps, [3, 2, 1], [2, 5, 4, 6])

    def test_undoing_the_earlier_pull_then_the_latest(self):
        steps = [self.own(6, 1), self.own(4, 2), ("pull", 5), ("pull", 7)]
        self.assert_undone(steps, [2, 3, 1], [7, 7, 4, 6])
        self.assert_undone(steps, [3, 2, 1], [7, 5, 4, 6])

    def test_a_pull_that_brought_an_older_copy_up_to_date_keeps_its_words(self):
        """The newer copy already said them, so the pull wrote the older one alone."""
        for kind in ("events", "labs"):
            for order, values in (([1, 3], [13, 13, 7]), ([1, 3, 2], [13, 13, 7, 4]), ([2, 3, 1], [13, 13, 7, 4])):
                with self.subTest(kind, undone=order):
                    ids = self.built(kind, [self.own(4, 1), self.own(7, 2), ("pull", 7), self.own(13, 3)])
                    self.merge()
                    self.assertEqual(self.undo_in_turn(kind, ids, order), [[(0, v)] for v in values])
            with self.subTest(kind, after_the_pull="no copy"):
                ids = self.built(kind, [self.own(4, 1), self.own(7, 2), ("pull", 7)])
                self.merge()
                self.assertEqual(self.undo_in_turn(kind, ids, [1, 2]), [[(0, 7)], [(0, 7)], [(0, 4)]])

    def test_random_histories_with_pulls_are_undone_as_one_records(self):
        """The merged record says what the latest import still there said: the copy it brought, or what it pulled."""
        rnd, wrong = random.Random(2603), []
        self.elsewhere()
        self.db.execute("PRAGMA synchronous=OFF")
        for case in range(150):
            kind = ("events", "lists", "labs")[case % 3]
            steps = [self.own(1, 1)]
            for value in range(2, rnd.randint(4, 7)):
                steps.append(self.own(value, value) if value == 2 or rnd.random() < 0.55 else ("pull", value))
            values = [s[1][0][2] if s[0] == "import" else s[1] for s in steps]
            order = list(range(len(steps)))[::-1]
            if rnd.random() < 0.4:
                rnd.shuffle(order)
            ids = self.built(kind, steps)
            self.merge()
            got = self.undo_in_turn(kind, ids, order)
            there = [set(range(len(steps))) - set(order[:n]) for n in range(len(order) + 1)]
            want = [[(0, values[max(t)])] if 0 in t else [] for t in there]
            if got != want:
                wrong.append((case, kind, values, steps, order, got, want))
        self.assertEqual((len(wrong), wrong[:2]), (0, []))

    # ---------------------------------------------------------------- rows that move, and what counts them

    def report(self, hemoglobin, note, flag=""):
        """One pull's import of a report: its hemoglobin (a result), and a text row with none. -> its labitem's id"""
        rows_ = [["Hemoglobin", str(hemoglobin), "g/dL", "", flag]] + ([["Note", note, "", "", ""]] if note else [])
        data = {"events": [{"id": "li", "t": self.T, "k": "labitem", "title": "CBC", "hidden": True,
                            "key": "fhir:DiagnosticReport/rep", **({"abn": 1} if flag else {})}],
                "details": {"li": {"type": "result", "order": "CBC", "rows": rows_,
                                   "keys": [self.ROWS["Hemoglobin"][1], "fhir:Observation/note"][:len(rows_)]}},
                "labs": [{"name": "Hemoglobin", "unit": "g/dL", "key": "fhir:lab:Hemoglobin",
                          "pts": [[self.T, hemoglobin, None, None, flag, str(hemoglobin)]]}], "costs": []}
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, data, "sync", fmt="fhir")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
        return self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()[0]

    def reports(self):
        """[(a lab event's rows' first two cells, its count of flagged rows)]"""
        return [([row[:2] for row in records._dec(r["detail"])["rows"]], records._dec(r["body"]).get("abn"))
                for r in self.db.execute("SELECT body, detail FROM events WHERE profile_id=? ORDER BY id", (self.pid,))
                if r["body"] != DAMAGED and records._dec(r["body"])["k"] == "labitem"]

    def test_a_row_merged_away_stays_away_after_an_undo(self):
        self.report(13, "seen")
        second = self.report(14, "as sent")
        pull = self.pull_import()
        r = self.db.execute("SELECT body, detail FROM events WHERE id=?", (second,)).fetchone()
        d = records._dec(r["detail"])
        with dbm.transaction(self.db):
            self.db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                            (pull, second, records._enc({"body": records._dec(r["body"]), "detail": d})))
            d = {**d, "rows": [d["rows"][0], ["Note", "corrected", "", "", ""]]}
            self.db.execute("UPDATE events SET detail=? WHERE id=?", (records._enc(d), second))
        self.merge()
        self.assertEqual(self.reports(), [([["Hemoglobin", "14"], ["Note", "seen"]], None), ([["Note", "corrected"]], None)])
        self.take_back(pull)
        self.assertEqual(self.reports()[1], ([["Note", "as sent"]], None))
        self.assertEqual(len(self.results()), 1)

    results = Repairs.results

    def test_the_merge_counts_the_flagged_rows_each_report_ends_with(self):
        for first, later in (("", "H"), ("H", "")):
            with self.subTest(first=first, later=later):
                self.fresh()
                self.report(13, "seen", first)
                self.report(14, "as sent", later)
                self.merge()
                self.assertEqual(self.reports(), [([["Hemoglobin", "14"], ["Note", "seen"]], 1 if later else None),
                                                  ([["Note", "as sent"]], None)])

    # ---------------------------------------------------------------- two changes of one import

    def test_two_changes_one_import_made_of_a_record_are_both_undone(self):
        """As an earlier release's merge kept two copies of one import."""
        with self.subTest("events"):
            iid, = self.imported("events", [(1, "", 1)])
            pull, eid = self.pull_import(), self.event_of(iid)
            self.update(pull, eid, "copy 2")
            self.update(pull, eid, "copy 3")
            self.take_back(pull)
            self.assertEqual(self.says("events", [iid]), [(0, 1)])
        with self.subTest("lists"):
            self.fresh()
            iid, = self.imported("lists", [(1, "", 1)])
            pull = self.pull_import()
            self.update_entry_named(pull, iid, "copy 2")
            self.update_entry_named(pull, iid, "copy 3")
            self.take_back(pull)
            self.assertEqual(self.says("lists", [iid]), [(0, 1)])
        with self.subTest("labs"):
            self.fresh()
            eid = self.lab({"Hemoglobin": 11})
            pull = self.pull_import()
            self.change_one(pull, eid, {"Hemoglobin": 12})
            self.change_one(pull, eid, {"Hemoglobin": 13})
            self.take_back(pull)
            self.assertEqual(self.results(), [11])
            self.assertEqual(self.reports(), [([["Hemoglobin", "11"]], None)])

    # ---------------------------------------------------------------- an own copy since named another server's

    def test_an_own_copy_named_since_is_not_joined_with_one_never_named(self):
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind):
                ids = self.built(kind, [self.own(1, 1), ("pull", 5, self.B), self.own(2, 2)])
                self.merge()
                self.assertEqual(self.says(kind, ids), [(0, 5), (2, 2)])
                self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 0})

    def test_two_own_copies_both_named_since_are_one(self):
        for kind in ("events", "labs"):   # (a pull changes a list's latest entry alone)
            with self.subTest(kind):
                ids = self.built(kind, [self.own(1, 1), self.own(2, 2), ("pull", 5, self.B)])
                self.merge()
                self.assertEqual(self.says(kind, ids), [(0, 5)])

    def test_an_own_copy_from_before_one_named_since_is_one_with_it(self):
        """Written last before the other was brought in, and nothing else of the key: the one record since named."""
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind):
                ids = self.built(kind, [self.own(1, 1), self.own(2, 2), ("pull", 3, self.B)])
                self.merge()
                self.assertEqual(self.undo_in_turn(kind, ids, [2, 1]), [[(0, 3)], [(0, 2)], [(0, 1)]])

    def test_an_entrys_change_from_before_it_was_named_since_is_still_its_own(self):
        """An import holding another server's entry too: the own one's changes are told apart by what it was then."""
        a, named, b, own, renamed = self.built("lists", [self.own(1, 1), ("pull", 9, self.B), ("import", [(2, self.C, 2), (3, "", 3)]),
                                                         ("pull", 4), ("pull", 5, self.B)])
        ids = [a, named, b, own, renamed]
        self.merge()
        self.assertEqual(self.undo_in_turn("lists", ids, [4, 3, 2, 1]),
                         [[(0, 5), (2, 2)], [(0, 4), (2, 2)], [(0, 3), (2, 2)], [(0, 9)], [(0, 1)]])

    def test_a_record_that_says_another_servers_words_is_not_its_own_at_a_later_start(self):
        for kind in ("events", "lists"):
            with self.subTest(kind):
                ids = self.built(kind, [self.own(1, 1), ("import", [(2, self.B, 2)])])
                self.merge()
                ids += self.imported(kind, [(3, "", 3)])
                self.merge()
                self.assertEqual(self.says(kind, ids), [(0, 2), (2, 3)])

    def test_each_of_an_imports_changes_is_the_entry_of_its_servers_as_it_was_then(self):
        """A pull naming b writes over the own entry, which says b from then on: its earlier change is still its."""
        iid, = self.imported("lists", [(1, self.C, 1), (2, "", 2)])
        first, then = self.pull("lists", 3), self.pull("lists", 5, self.B)
        self.merge()
        self.assertEqual(self.entries_in(iid), ["copy 1", "copy 5"])
        self.take_back(then)
        self.assertEqual(self.entries_in(iid), ["copy 1", "copy 3"])
        self.take_back(first)
        self.assertEqual(self.entries_in(iid), ["copy 1", "copy 2"])

    # ---------------------------------------------------------------- no word is lost

    def held(self, kind):
        """(current, kept): the copies' words the records say, and those their changes keep (a lab's, its rows' values
        and its results', each as ("row"|"point", value))."""
        current, kept = set(), set()
        num = lambda words: int(words.split()[-1])   # noqa: E731
        changes = lambda where, i: [records._dec(r[0]) for r in   # noqa: E731
                                    self.db.execute(f"SELECT previous FROM sync_changes WHERE {where}=?", (i,))]
        for imp in self.db.execute("SELECT id, meta FROM imports WHERE profile_id=?", (self.pid,)).fetchall():
            if kind == "lists":
                current |= {num(x["name"]) for x in records._dec(imp["meta"]).get("problems") or [] if x["key"] == "fhir:Condition/1"}
                for p in changes("meta_import", imp["id"]):
                    kept |= {num(x["name"]) for x in [p["entry"], *(p.get("copies") or [])] if x["key"] == "fhir:Condition/1"}
                continue
            for e in self.db.execute("SELECT id, body, detail FROM events WHERE import_id=?", (imp["id"],)).fetchall():
                body = records._dec(e["body"])
                if kind == "events" and body["key"] == "fhir:Encounter/1":
                    current.add(num(body["title"]))
                    for p in changes("event_id", e["id"]):
                        kept |= {num(x["body"]["title"]) for x in [p, *(p.get("copies") or [])]}
                elif kind == "labs" and body["k"] == "labitem":
                    current |= {("row", int(row[1])) for row in records._dec(e["detail"])["rows"]}
                    for p in changes("event_id", e["id"]):
                        kept |= {("row", int(row[1])) for row in p["detail"]["rows"]}
                        kept |= {("point", point[1]) for _, point in p.get("results") or []}
                        for row, point in p.get("copies") or []:
                            kept |= {("row", int(row[1])), *([("point", point[1])] if point else [])}
            if kind == "labs":
                current |= {("point", records._dec(r[0])[1]) for r in
                            self.db.execute("SELECT body FROM results WHERE import_id=?", (imp["id"],))}
        return current, kept

    def test_no_word_ever_brought_in_is_lost(self):
        """Random histories of imports, pulls of two servers and starts, nothing undone: every word a record ever said is
        in a record or in its changes."""
        rnd, wrong = random.Random(2610), []
        self.elsewhere()
        self.db.execute("PRAGMA synchronous=OFF")
        for case in range(240):
            kind, both = ("events", "lists", "labs")[case % 3], case % 2 == 0
            self.fresh()
            brought, done, value = set(), [], 0
            for _ in range(rnd.randint(4, 9)):
                what = rnd.choice(("import", "import", "pull", "pull", "start"))
                if what == "import" or not done:
                    held = []
                    for _ in range(rnd.choice((1, 1, 2))):
                        value += 1
                        held.append((value, rnd.choice(("", "", self.B)), value))
                    done.append(("import", held))
                    self.imported(kind, held, both=both)
                elif what == "pull":
                    value += 1
                    done.append(("pull", value, rnd.choice(("", self.B))))
                    self.pull(kind, *done[-1][1:], both=both)
                else:
                    done.append(("start",))
                    self.merge()
                current, kept = self.held(kind)
                brought |= current
                if brought - current - kept:
                    wrong.append((case, kind, both, done, sorted(brought - current - kept)))
                    break
        self.assertEqual((len(wrong), sorted(wrong, key=lambda w: len(w[3]))[:2]), (0, []))

    def test_an_older_copys_words_between_two_pulls_keep_the_copies_apart(self):
        """One record's changes have no place for them, so merged they would be nowhere."""
        for kind in ("events", "lists", "labs"):
            with self.subTest(kind):
                self.fresh()
                one, two = self.imported(kind, [(1, "", 4)], [(2, "", 7)])
                for value in (5, 7):
                    pull = self.pull_import()
                    if kind == "events":
                        self.update(pull, self.event_of(one), f"copy {value}")
                    elif kind == "lists":
                        self.update_entry_named(pull, one, f"copy {value}")
                    else:
                        self.change_one(pull, self.event_of(one), {"Hemoglobin": value})
                dbm.meta_set(self.db, records.COPIES, "1")
                log = io.StringIO()
                with contextlib.redirect_stdout(log):
                    records.merge_copies(self.db)
                self.assertIn("apart, as making them one would have lost or written over what one of them says", log.getvalue())
                self.assertNotIn("read or key", log.getvalue())
                self.assertEqual(self.says(kind, [one, two]), [(0, 7), (1, 7)])
                current, kept = self.held(kind)
                self.assertIn(("row", 5) if kind == "labs" else 5, kept)
                self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 1})

    # ---------------------------------------------------------------- a lab event merged at two starts

    def platelet_keys(self, ids, given):
        """These imports' platelet rows with their record's key, or without it (as before backfill_keys gave one)."""
        def set_(d):
            for j, row in enumerate(d.get("rows") or []):
                if row[0] == "Platelets":
                    d["keys"][j] = self.ROWS["Platelets"][1] if given else None
        for iid in ids:
            for e in self.db.execute("SELECT id, body, detail FROM events WHERE import_id=?", (iid,)).fetchall():
                if records._dec(e["body"])["k"] != "labitem":
                    continue
                d = records._dec(e["detail"])
                set_(d)
                self.db.execute("UPDATE events SET detail=? WHERE id=?", (records._enc(d), e["id"]))
                for c in self.db.execute("SELECT id, previous FROM sync_changes WHERE event_id=?", (e["id"],)).fetchall():
                    p = records._dec(c["previous"])
                    set_(p["detail"])
                    self.db.execute("UPDATE sync_changes SET previous=? WHERE id=?", (records._enc(p), c["id"]))

    def test_a_lab_event_merged_at_two_starts_keeps_what_the_first_one_kept(self):
        """Its hemoglobin at one start, its platelets (given their keys since) at the next: each undo as merged at once."""
        one, two, three = ("import", [(1, "", 4)]), ("import", [(2, "", 7)]), ("import", [(4, "", 13)])
        for steps, order in (*(([one, two, ("pull", 7), three], list(o)) for o in itertools.permutations((1, 2, 3))),
                             ([one, ("import", [(2, "", 7), (3, "", 8)])], [1])):
            with self.subTest(steps=steps, undone=order):
                seen = {}
                for starts in (1, 2):
                    self.fresh()
                    ids = []
                    for step in steps:
                        ids += self.imported("labs", step[1], both=True) if step[0] == "import" else \
                            [self.pull("labs", step[1], both=True)]
                    if starts == 2:
                        self.platelet_keys(ids[1:], False)
                        self.merge()
                        self.platelet_keys(ids, True)
                    self.merge()
                    words = set().union(*self.held("labs"))
                    seen[starts] = words, self.undo_in_turn("labs", ids, order)
                self.assertEqual(seen[2], seen[1])

    def test_a_result_merged_away_leaves_no_change_naming_it(self):
        self.report(13, "seen")
        second = self.report(14, "as sent")
        pull = self.pull_import()
        self.change_one(pull, second, {"Hemoglobin": 15})
        self.merge()
        there = {r[0] for r in self.db.execute("SELECT id FROM results")}
        named = [rid for r in self.db.execute("SELECT previous FROM sync_changes")
                 for rid, _ in records._dec(r[0]).get("results") or []]
        self.assertEqual((len(there), set(named) - there), (1, set()))
        self.assertTrue(named)


class LabReportsMerged(unittest.TestCase):
    """What a merge of a lab report's copies keeps of the report itself, whose it is, and how its lab days count it."""
    serial, OWN, B, C, ROWS = Repairs.serial, Repairs.OWN, Repairs.B, Repairs.C, Repairs.ROWS
    setUpClass = Repairs.__dict__["setUpClass"]
    (setUp, merge, take_back, pull_import, results, elsewhere, damage) = (
        Repairs.setUp, Repairs.merge, UndoingAfterAMerge.take_back, Repairs.pull_import, Repairs.results,
        Repairs.elsewhere, Repairs.damage)
    T = "2025-03-04T09:00:00"

    def report(self, rows, said="final", note="", server="", at=""):
        """One pull's import of the report "rep" and its lab day: rows {test: (value, flag)}, said its status, note the
        lab's comment on it, at each row's own version. -> (the import, its lab event)"""
        v = {**({"server": server} if server else {}), **({"rows": {self.ROWS[n][1]: {"at": at} for n in rows}} if at else {})}
        ver = {"ver": v} if v else {}
        flagged = {"abn": n} if (n := sum(1 for _, f in rows.values() if f)) else {}
        data = {"events": [{"id": "d", "t": self.T, "k": "lab", "title": common.lab_day_title(len(rows)), "key": "fhir:labday:2025-03-04", **flagged},
                           {"id": "li", "t": self.T, "k": "labitem", "title": "CBC", "sub": said, "hidden": True,
                            "key": "fhir:DiagnosticReport/rep", **ver, **flagged}],
                "details": {"d": {"type": "labday", "ids": ["li"]},
                            "li": {"type": "result", "order": "CBC", "status": said, "comments": [note] if note else [],
                                   "rows": [[n, str(v), self.ROWS[n][0], "", f] for n, (v, f) in rows.items()],
                                   "keys": [self.ROWS[n][1] for n in rows]}},
                "labs": [{"name": n, "unit": self.ROWS[n][0], "key": f"fhir:lab:{n}", "pts": [[self.T, v, None, None, f, str(v)]]}
                         for n, (v, f) in rows.items()], "costs": []}
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, data, "sync", fmt="fhir")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
        return iid, next(r["id"] for r in self.db.execute("SELECT id, body FROM events WHERE import_id=?", (iid,))
                         if records._dec(r["body"])["k"] == "labitem")

    def event(self, eid):
        r = self.db.execute("SELECT body, detail FROM events WHERE id=?", (eid,)).fetchone()
        return r and (records._dec(r["body"]), records._dec(r["detail"]))

    def said(self, eid):
        """(its line's status, its details' status, the comments, its rows' values, its count of flagged rows)"""
        body, d = self.event(eid)
        return body["sub"], d["status"], d["comments"], [row[1] for row in d["rows"]], body.get("abn")

    def reports_say(self, eid, said, note):
        """A pull's change of a report's own details, in each of these lab events (sync._set_rows)."""
        pull = self.pull_import()
        with dbm.transaction(self.db):
            sync._set_rows(self.db, self.pid, pull, {}, {e: {**{k: v for k, v in self.event(e)[1].items() if k not in sync.ROW_FIELDS},
                                                             "status": said, "comments": [note]} for e in eid})
        return pull

    def amend(self, pull, eid, value, row=True, n=0):
        """A pull's amendment of the report's nth test (the hemoglobin), as it was written while copies were unmerged:
        the result, and, only for one of them (row), its row."""
        iid = self.db.execute("SELECT import_id FROM events WHERE id=?", (eid,)).fetchone()[0]
        body, d = self.event(eid)
        r = self.db.execute("SELECT id, body FROM results WHERE import_id=? ORDER BY id", (iid,)).fetchall()[n]
        was = records._dec(r["body"])
        self.db.execute("UPDATE results SET body=? WHERE id=?", (records._enc([was[0], value, None, None, "", str(value)]), r["id"]))
        self.db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                        (pull, eid, records._enc({"body": body, "detail": d, "results": [[r["id"], was]]})))
        if row:
            d = {**d, "rows": [[x[0], str(value), *x[2:]] if j == n else x for j, x in enumerate(d["rows"])]}
            self.db.execute("UPDATE events SET detail=? WHERE id=?", (records._enc(d), eid))

    def test_the_kept_report_says_what_the_latest_copy_does(self):
        for value in (14, 13):
            with self.subTest(value=value):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                _, e = self.report({"Hemoglobin": (13, "")}, "preliminary", "seen")
                later, _ = self.report({"Hemoglobin": (value, "H")}, "final", "corrected")
                self.merge()
                self.assertEqual(len(self.results()), 1)
                self.assertEqual(self.said(e), ("final", "final", ["corrected"], [str(value)], 1))
                self.take_back(later)
                self.assertEqual(self.said(e), ("preliminary", "preliminary", ["seen"], ["13"], None))

    def test_three_copies_of_a_report_are_undone_in_any_order(self):
        said = {1: ("s1", "s1", ["n1"], ["11"], None), 2: ("s2", "s2", ["n2"], ["12"], None), 3: ("s3", "s3", ["n3"], ["13"], None)}
        for order in ([3, 2], [2, 3]):
            with self.subTest(order=order):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                made = {n: self.report({"Hemoglobin": (10 + n, "")}, f"s{n}", f"n{n}") for n in (1, 2, 3)}
                self.merge()
                there, e = {1, 2, 3}, made[1][1]
                self.assertEqual(self.said(e), said[3])
                for n in order:
                    self.take_back(made[n][0])
                    there.discard(n)
                    self.assertEqual(self.said(e), said[max(there)], sorted(there))

    def test_a_syncs_words_the_shown_copy_already_had_stay_until_it_is_undone(self):
        """It changed the earlier copy alone: undoing the later copy's import leaves what the sync said."""
        _, e1 = self.report({"Hemoglobin": (13, "")}, "final", "a")
        two, _ = self.report({"Hemoglobin": (13, "")}, "final", "c")
        pull = self.reports_say([e1], "final", "c")
        self.merge()
        self.take_back(two)
        self.assertEqual(self.said(e1)[2], ["c"])
        self.take_back(pull)
        self.assertEqual(self.said(e1)[2], ["a"])

    def test_a_copy_repeating_a_reports_words_has_brought_them_too(self):
        """The middle import undone: what the later copy repeats stays, its comment, status and server's name."""
        theirs = records._server_of({"ver": {"server": self.B}}, self.OWN)
        for name, middle, want in (("comment", ("final", "b"), ("final", ["b"], "")),
                                   ("status", ("amended", "a"), ("amended", ["a"], "")),
                                   ("server", ("final", "a", self.B), ("final", ["a"], theirs))):
            with self.subTest(name):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                _, e = self.report({"Hemoglobin": (13, "")}, "final", "a")
                two, three = (self.report({"Hemoglobin": (13, "")}, *middle)[0] for _ in range(2))
                self.merge()
                says = lambda: (*self.said(e)[1:3], self.named(e))   # noqa: E731
                self.assertEqual(says(), want)
                self.take_back(two)
                self.assertEqual(says(), want)
                self.take_back(three)
                self.assertEqual(says(), ("final", ["a"], ""))

    def test_a_copy_repeating_a_value_has_brought_it_too(self):
        """13, then 14 (a copy's, or a sync's), then a copy saying 14 again: undone in any order, the row and the result
        say what the latest still there did; all of it goes with the first."""
        for middle, order in itertools.product(("copy", "sync"), itertools.permutations((0, 1, 2))):
            with self.subTest(middle=middle, undone=order):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                one, e = self.report({"Hemoglobin": (13, "")})
                if middle == "copy":
                    two = self.report({"Hemoglobin": (14, "")})[0]
                else:
                    two = self.pull_import()
                    self.amend(two, e, 14)
                ids, there = (one, two, self.report({"Hemoglobin": (14, "")})[0]), {0, 1, 2}
                self.merge()
                for n in (None, *order):
                    if n is not None:
                        self.take_back(ids[n])
                        there.discard(n)
                    want = [] if 0 not in there else [14 if there & {1, 2} else 13]
                    got = [int(v) for v in self.said(e)[3]] if self.event(e) else []
                    self.assertEqual((got, self.results()), (want, want), sorted(there))

    def test_a_syncs_change_of_the_report_between_copies_is_undone_in_turn(self):
        for first in ("sync", "copy"):
            with self.subTest(undone_first=first):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                _, e1 = self.report({"Hemoglobin": (13, "")}, "final", "a")
                two, e2 = self.report({"Hemoglobin": (13, "")}, "final", "b")
                pull = self.reports_say([e1, e2], "amended", "c")
                self.merge()
                says = lambda: self.said(e1)[1:3]   # noqa: E731
                self.assertEqual(says(), ("amended", ["c"]))
                if first == "sync":
                    self.take_back(pull)
                    self.assertEqual(says(), ("final", ["b"]))
                    self.take_back(two)
                else:
                    self.take_back(two)
                    self.assertEqual(says(), ("amended", ["c"]))
                    self.take_back(pull)
                self.assertEqual(says(), ("final", ["a"]))

    def test_copies_stay_apart_where_a_word_of_the_report_would_be_lost(self):
        """A pull wrote the earlier copy alone after the later was brought: no state of the two as one would say it."""
        _, e1 = self.report({"Hemoglobin": (13, "")}, "final", "a")
        _, e2 = self.report({"Hemoglobin": (13, "")}, "final", "b")
        self.reports_say([e1], "amended", "c")
        self.merge()
        self.assertEqual(len(self.results()), 2)
        self.assertEqual((self.said(e1)[2], self.said(e2)[2]), (["c"], ["b"]))

    def test_each_row_keeps_its_own_version(self):
        _, e = self.report({"Hemoglobin": (13, ""), "Platelets": (200, "")}, at="2025-01-01")
        self.report({"Hemoglobin": (14, "")}, at="2025-02-01")
        self.merge()
        self.assertEqual(self.event(e)[0]["ver"]["rows"],
                         {self.ROWS["Hemoglobin"][1]: {"at": "2025-02-01"}, self.ROWS["Platelets"][1]: {"at": "2025-01-01"}})

    def real_pull(self, note, value, row_of_all):
        """A pull's note and value written into every copy, the value's row into all of them, or (row_of_all False) into
        the latest alone, as before."""
        items = [r["id"] for r in self.db.execute("SELECT id, body FROM events WHERE profile_id=? ORDER BY id", (self.pid,))
                 if records._dec(r["body"])["k"] == "labitem"]
        befores, pull = {e: self.event(e) for e in items}, self.pull_import()
        for e in items:
            body, d = befores[e]
            rows = {0: ["Hemoglobin", str(value), *d["rows"][0][2:]]} if row_of_all or e == items[-1] else {}
            with dbm.transaction(self.db):
                sync._set_rows(self.db, self.pid, pull, {e: rows}, {e: {**{k: v for k, v in d.items() if k not in sync.ROW_FIELDS},
                                                                        "comments": [note]}})
            r = self.db.execute("""SELECT r.id, r.body FROM results r JOIN events e ON e.import_id = r.import_id
                                   WHERE e.id=?""", (e,)).fetchone()
            was = records._dec(r["body"])
            if was[1] != value:
                self.db.execute("UPDATE results SET body=? WHERE id=?", (records._enc([was[0], value, None, None, "", str(value)]), r["id"]))
                c = self.db.execute("SELECT id, previous FROM sync_changes WHERE import_id=? AND event_id=?", (pull, e)).fetchone()
                previous = records._dec(c["previous"]) if c else {"body": body, "detail": d}
                self.db.execute("DELETE FROM sync_changes WHERE import_id=? AND event_id=?", (pull, e))
                self.db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                                (pull, e, records._enc({**previous, "results": [[r["id"], was]]})))
        return pull

    def test_random_histories_of_reports_and_syncs_say_what_the_latest_still_there_did(self):
        """Copies of a report and syncs writing into all of them, merged, then undone in any order: the line is the
        latest copy's still there, the lab's comment and the value the latest copy's or sync's."""
        rnd, wrong = random.Random(2612), []
        self.elsewhere()
        self.db.execute("PRAGMA synchronous=OFF")
        for case in range(150):
            self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
            steps, ids, row_of_all = [], [], case % 3 != 2
            for n in range(rnd.randint(2, 6)):
                value = 10 + n
                if not n or rnd.random() < 0.55:
                    ids.append(self.report({"Hemoglobin": (value, "")}, f"s{n}", f"n{n}")[0])
                    steps.append((f"s{n}", f"n{n}", value))
                    continue
                note = f"n{n}"
                if case % 3 == 1 and rnd.random() < 0.7:   # the words the step before had: written on the others alone
                    note, value = steps[-1][1:]
                says = [self.said(r["id"])[2:4] for r in self.db.execute("SELECT id, body FROM events WHERE profile_id=?", (self.pid,))
                        if records._dec(r["body"])["k"] == "labitem"]
                if any(s != ([note], [str(value)]) for s in says):
                    ids.append(self.real_pull(note, value, row_of_all))
                    steps.append((None, note, value))
            self.merge()
            order = list(range(len(steps)))[::-1]
            if rnd.random() < 0.6:
                rnd.shuffle(order)
            there = set(range(len(steps)))
            for i in [None, *order]:
                if i is not None:
                    self.take_back(ids[i])
                    there.discard(i)
                got = [(b["sub"], d["comments"][0], int(d["rows"][0][1])) for b, d in
                       (self.event(r["id"]) for r in self.db.execute("SELECT id, body FROM events WHERE profile_id=? ORDER BY id", (self.pid,)))
                       if b["k"] == "labitem"], self.results()
                if 0 in there:
                    line = [steps[j][0] for j in sorted(there) if steps[j][0]][-1]
                    want = [(line, *steps[max(there)][1:])], [steps[max(there)][2]]
                else:
                    want = [], []
                if got != want:
                    wrong.append((case, steps, order, i, got, want))
                    break
        self.assertEqual((len(wrong), wrong[:2]), (0, []))

    # ---------------------------------------------------------------- rows a pull left behind their results

    def test_a_row_left_behind_its_result_is_paired_by_it(self):
        for stale in (1, 2):
            with self.subTest(copy_left_behind=stale):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                (one, e1), (two, e2) = (self.report({"Hemoglobin": (v, "")}) for v in (13, 14))
                pull = self.pull_import()
                for n, e in ((1, e1), (2, e2)):
                    self.amend(pull, e, 15, row=n != stale)
                self.merge()
                self.assertEqual((self.results(), self.said(e1)[3], self.event(e2)), ([15], ["15"], None))
                self.take_back(pull)
                self.assertEqual((self.results(), self.said(e1)[3]), ([14], ["14"]))
                self.take_back(two)
                self.assertEqual((self.results(), self.said(e1)[3]), ([13], ["13"]))

    def test_a_row_left_behind_is_put_right_in_every_state_since(self):
        """A later sync of another row keeps what the row said then: undoing the earlier ones, in any order, leaves the
        row and its result agreeing."""
        for pulls, stale, first in itertools.product((1, 2), (1, 2), ("earliest", "latest")):
            with self.subTest(pulls=pulls, copy_left_behind=stale, undone_first=first):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                (one, e1), (two, e2) = (self.report({"Hemoglobin": (13, ""), "Platelets": (v, "")}) for v in (455, 202))
                made = {value: self.pull_import() for value in (203, 204)[:pulls]}
                for value, pull in made.items():
                    for n, e in ((1, e1), (2, e2)):
                        self.amend(pull, e, value, row=n != stale, n=1)
                other = self.pull_import()
                for e in (e1, e2):
                    self.amend(other, e, 14)
                self.merge()

                def says(*want):
                    self.assertEqual(([int(v) for v in self.said(e1)[3]], sorted(self.results())), (list(want), list(want)))
                there = sorted(made)
                says(14, there[-1])
                for value in (sorted(made) if first == "earliest" else sorted(made, reverse=True)):
                    there.remove(value)
                    self.take_back(made[value])
                    says(14, max(there, default=202))
                self.take_back(other)
                says(13, 202)
                self.take_back(two)
                says(13, 455)

    def test_a_row_with_a_result_of_its_own_takes_no_other_left_behind(self):
        """Two results of one import, the second saying something else now but once what the row says."""
        one, e1 = self.report({"Hemoglobin": (13, "")})
        self.report({"Hemoglobin": (13, "")})
        was = records._dec(self.db.execute("SELECT body FROM results WHERE import_id=?", (one,)).fetchone()["body"])
        rid = self.db.execute("""INSERT INTO results(profile_id, series_id, import_id, body)
                                 SELECT profile_id, series_id, import_id, ? FROM results WHERE import_id=?""",
                              (records._enc([was[0], 15, None, None, "", "15"]), one)).lastrowid
        body, d = self.event(e1)
        self.db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                        (self.pull_import(), e1, records._enc({"body": body, "detail": d, "results": [[rid, was]]})))
        self.merge()
        self.assertEqual((sorted(self.results()), self.said(e1)[3]), ([13, 15], ["13"]))

    # ---------------------------------------------------------------- whose a merged lab event is

    def named(self, eid):
        return records._server_of(self.event(eid)[0], self.OWN)

    def test_a_merged_lab_event_is_of_the_server_whose_words_it_says(self):
        _, e = self.report({"Hemoglobin": (13, "")})
        self.report({"Hemoglobin": (14, "")}, "amended", server=self.B)
        self.merge()
        self.assertEqual(self.named(e), records._server_of({"ver": {"server": self.B}}, self.OWN))
        before, pull = self.event(e), self.pull_import()
        with dbm.transaction(self.db):   # another server's report of the same id
            sync._update_in_place(self.db, self.pid, pull, [{**before[0], "id": "li", "ver": {"server": self.C}, "sub": "theirs"}],
                                  {"li": {**before[1], "status": "theirs"}}, {}, cid=self.conn, base=self.OWN)
        self.assertEqual(self.event(e), before, "not written over")

    def test_own_then_anothers_then_own_stays_two_lab_events(self):
        _, e = self.report({"Hemoglobin": (13, "")})
        self.report({"Hemoglobin": (14, "")}, server=self.B)
        self.merge()
        _, third = self.report({"Hemoglobin": (15, "")})
        self.merge()
        self.assertEqual((sorted(self.results()), self.said(e)[3], self.said(third)[3]), ([14, 15], ["14"], ["15"]))

    def test_rows_from_two_other_servers_are_not_put_in_one_lab_event(self):
        _, e = self.report({"Hemoglobin": (13, ""), "Platelets": (200, "")})
        self.report({"Hemoglobin": (14, "")}, server=self.B)
        self.report({"Platelets": (210, "")}, server=self.C)
        self.merge()
        self.assertEqual(sorted(self.results()), [13, 14, 200, 210])
        self.assertEqual(records.repair_state(self.db), {"owed": False, "left": 2})

    # ---------------------------------------------------------------- the lab days that count the rows

    def days(self, iid):
        """The import's lab day's (title, count of flagged rows)."""
        return next(((b["title"], b.get("abn")) for r in self.db.execute("SELECT body FROM events WHERE import_id=?", (iid,))
                     if (b := records._dec(r["body"]))["k"] == "lab"), None)

    def test_a_lab_day_counts_what_its_report_still_holds(self):
        one, _ = self.report({"Hemoglobin": (13, "")})
        two, e2 = self.report({"Hemoglobin": (14, ""), "Platelets": (200, "H")})
        self.merge()
        self.assertEqual((self.said(e2)[3], self.days(two)), (["200"], ("1 lab result", 1)))
        self.assertEqual(self.days(one), ("1 lab result", None))

    def test_a_lab_days_count_of_flagged_rows_follows_an_undo(self):
        one, _ = self.report({"Platelets": (200, "")})
        two, _ = self.report({"Platelets": (200, "H")})
        self.merge()
        self.assertEqual(self.days(one), ("1 lab result", 1))
        self.take_back(two)
        self.assertEqual(self.days(one), ("1 lab result", None))

    def test_an_undo_never_puts_back_a_lab_days_count_of_rows_merged_away(self):
        self.report({"Hemoglobin": (13, "")})
        two, e2 = self.report({"Hemoglobin": (14, ""), "Platelets": (200, "")})
        pull = self.pull_import()   # flags the platelets, its lab day with it (sync._link_labdays)
        day = self.db.execute("SELECT id, import_id, body, detail FROM events WHERE import_id=? ORDER BY id LIMIT 1", (two,)).fetchone()
        with dbm.transaction(self.db):
            sync._set_rows(self.db, self.pid, pull, {e2: {1: ["Platelets", "200", "K/uL", "", "H"]}})
            sync._changing(self.db, pull, day)
            self.db.execute("UPDATE events SET body=? WHERE id=?",
                            (records._enc(sync._labday_body(self.db, records._dec(day["body"]), [e2])), day["id"]))
        self.merge()
        self.assertEqual(self.days(two), ("1 lab result", 1))
        self.take_back(pull)
        self.assertEqual(self.days(two), ("1 lab result", None))


class LabRowsKeys(unittest.TestCase):
    """A lab event nobody can read doesn't stop the start-up repair that gives a connection's lab rows their own records
    (sync.backfill_keys, upgrades from before schema version 40)."""
    serial = Repairs.serial
    setUpClass = Repairs.__dict__["setUpClass"]
    setUp, damage, mend, row = Repairs.setUp, Repairs.damage, Repairs.mend, Repairs.row
    ROW = ["Hemoglobin", "13", "g/dL", "", ""]

    def labitem(self):
        """A lab event a pull saved before rows had keys. -> its id"""
        data = {"events": [{"id": 1, "t": "2025-03-04T08:00:00", "k": "labitem", "title": "CBC", "hidden": True,
                            "key": "fhir:DiagnosticReport/rep"}],
                "details": {"1": {"type": "result", "order": "CBC", "rows": [list(self.ROW)]}}}
        with dbm.transaction(self.db):
            iid = records.store(self.db, self.pid, data, "sync", fmt="fhir")
            self.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (self.conn, iid))
        return self.db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()[0]

    def give(self):
        """The repair, with a store whose whole set says whose the row is. -> how many it gave keys, and its log"""
        full = {"events": [{"id": 7, "k": "labitem", "key": "fhir:DiagnosticReport/rep"}],
                "details": {"7": {"rows": [self.ROW], "keys": ["fhir:Observation/hgb"]}}}
        out = io.StringIO()
        # weakened: the two stand in for what a source once sent; backfill_keys, which is tested, is the server's own
        with mock.patch.object(sync, "_load_store", lambda *_: {"resources": [1, 2]}), \
                mock.patch.object(sync, "_whole", lambda *_: full), contextlib.redirect_stdout(out):   # weakened: as above
            return sync.backfill_keys(self.db), out.getvalue()

    def keys(self, eid):
        return records._dec(self.db.execute("SELECT detail FROM events WHERE id=?", (eid,)).fetchone()[0]).get("keys")

    def test_an_unreadable_event_is_left_and_the_rest_get_their_keys(self):
        from server import repairs
        for column in ("body", "detail"):
            with self.subTest(column):
                self.db.execute("DELETE FROM imports WHERE profile_id=?", (self.pid,))
                repairs.forget()
                bad, good = self.labitem(), self.labitem()
                was = self.db.execute(f"SELECT {column} FROM events WHERE id=?", (bad,)).fetchone()[0]
                self.db.execute(f"UPDATE events SET {column}=? WHERE id=?", (DAMAGED, bad))
                before = self.row(bad)
                dbm.meta_set(self.db, sync.KEYS_TO_GIVE, "1")
                self.addCleanup(dbm.meta_set, self.db, sync.KEYS_TO_GIVE, None)
                self.assertEqual(sync.repair_state(self.db), {"owed": True, "left": 0})
                given, log = self.give()
                self.assertEqual((given, self.keys(good)), (1, ["fhir:Observation/hgb"]))
                self.assertEqual(self.row(bad), before, "as it was")
                self.assertEqual(sync.repair_state(self.db), {"owed": False, "left": 1})
                self.assertTrue(dbm.meta_get(self.db, sync.KEYS_TO_GIVE), "tried again at the next start")
                self.assertNotIn("Hemoglobin", log)
                self.db.execute(f"UPDATE events SET {column}=? WHERE id=?", (was, bad))
                self.assertEqual(self.give()[0], 1)
                self.assertEqual(self.keys(bad), ["fhir:Observation/hgb"])
                self.assertEqual(sync.repair_state(self.db), {"owed": False, "left": 0})
                self.assertIsNone(dbm.meta_get(self.db, sync.KEYS_TO_GIVE))


if __name__ == "__main__":
    unittest.main()
