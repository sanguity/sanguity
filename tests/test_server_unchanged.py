"""The engine both a server and the phone app run: what only the phone does differently is behind config.PHONE, and a
server's answer is the one it gave before the phone app (0.4.2). Each case is asked both ways.

  python3 tests/test_server_unchanged.py
"""
import atexit, errno, gzip, itertools, json, os, shutil, sqlite3, sys, tempfile, unittest, zlib
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if "server.config" not in sys.modules:   # alone; run with tests/test_api.py, the app is already set up there
    TMP = tempfile.mkdtemp(prefix="sanguity-unchanged-test-")
    atexit.register(shutil.rmtree, TMP, True)
    os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"),
                      SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), PASSWORD_MIN_LENGTH="12",
                      SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
    os.makedirs(os.path.join(TMP, "records"), exist_ok=True)

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, activity, config, crossmatch, crypto, cycle_tracking, db as dbm, ecg, edits, export, fhir_export,   # noqa: E402
                    history, jobs, kinds, main, profiles as prof, records, settings_import, supply, watch_keys, watch_store)
from server.importers import ccda   # noqa: E402

PW = "copper lantern harbor quietly"
KEY = "ecg:" + "b" * 16


def phone(on=True):
    return mock.patch.object(config, "PHONE", on)   # weakened: config.PHONE is the switch under test, read at call time


def both(do):
    """(a server's answer, the phone's) of do(), the error's type where it raises."""
    def one(on):
        with phone(on):
            try:
                return do()
            except Exception as e:   # weakened: which error is what's compared
                return type(e)
    return one(False), one(True)


class Rules(unittest.TestCase):
    """What reads a value nobody wrote: a server stops at it or keeps it as it did, the phone passes over it."""

    def test_an_events_folded_and_a_lab_days_ids(self):
        self.assertEqual(both(lambda: edits.folded({edits.FOLDED: ["x", [1, "2024-01-01"]]})), (["x", [1, "2024-01-01"]], [[1, "2024-01-01"]]))
        self.assertEqual(both(lambda: edits.folded({edits.FOLDED: 5})), (5, ()))
        self.assertEqual(both(lambda: edits.listed({"ids": [1, 1, [2]]})), ([1, 1, [2]], [1]))
        self.assertEqual(both(lambda: edits.listed("x")), (AttributeError, []))
        day = {edits.FOLDED: [[1, "2024-01-01", [7]], 3]}
        self.assertEqual(both(lambda: crossmatch._folded(day)), ([(1, "2024-01-01", [7])], []))

    def test_a_field_only_the_phone_reads(self):
        data = {"events": [], "details": {}, "labs": [], "costs": [], "problems": [{"name": "x", "dated": 5}]}
        server, its = both(lambda: kinds.wrong(data))
        self.assertEqual(server, [])
        self.assertTrue(its)

    def test_a_stored_value_of_a_field_only_the_phone_reads(self):
        stored = [{"name": "Asthma", "dated": {"on": "no text"}}]
        server, its = both(lambda: kinds.read("meta", {"problems": stored}))
        self.assertEqual((server, its), ({"problems": stored}, {"problems": [{"name": "Asthma"}]}))

    def test_a_problems_and_an_allergys_impossible_date_is_said_once(self):
        """(#1360) Two dates that aren't on the calendar are "2 dates" in the warning, on both, whatever reads them again."""
        def entry(day, name, more):
            return (f'<entry><act classCode="ACT" moodCode="EVN"><statusCode code="active"/><entryRelationship typeCode="SUBJ">'
                    f'<observation classCode="OBS" moodCode="EVN"><effectiveTime><low value="{day}"/></effectiveTime>{name}{more}'
                    '</observation></entryRelationship></act></entry>')

        def section(code, title, x):
            return f'<component><section><code code="{code}" codeSystem="2.16.840.1.113883.6.1"/><title>{title}</title>{x}</section></component>'
        value = '<value xsi:type="CD" code="1" displayName="Made-up ache"/>'
        body = section("11450-4", "Problems", entry("20230230", value, "")) + section("48765-2", "Allergies", entry(
            "20230231", value, '<participant typeCode="CSM"><participantRole><playingEntity><name>Quince</name></playingEntity></participantRole></participant>'))
        with tempfile.TemporaryDirectory() as d:
            with open(p := os.path.join(d, "made-up.xml"), "w", encoding="utf-8") as f:
                f.write('<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                        '<templateId root="2.16.840.1.113883.10.20.22.1.2"/><effectiveTime value="20260401"/>'
                        f'<component><structuredBody>{body}</structuredBody></component></ClinicalDocument>')
            for out in both(lambda: ccda.parse({"made-up.xml": p})):
                self.assertEqual(len(out["data"]["problems"]), 2, out)
                self.assertIn("2 dates in the upload don't exist", " ".join(out["warnings"]))

    def test_files_left_out_of_an_export(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE jobs(profile_id, upload_id, state, summary)")
        db.execute("INSERT INTO jobs VALUES(1, 2, 'done', ?)", (crypto.enc(json.dumps({"left_out": ["a"]})),))
        self.assertEqual(both(lambda: jobs.not_read(db, 1)), (set(), {(2, "a")}))


class Kept(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx, cls.db = TestClient(main.app).__enter__(), dbm.connect()
        cls.uid, _ = accounts.create(cls.db, "unchanged-ada", password=PW)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)

    def profile(self):
        return prof.create_profile(self.db, "Unchanged", owner_id=self.uid)

    def store(self, pid, **data):
        with dbm.transaction(self.db):
            return records.store(self.db, pid, {"events": [], "details": {}, "labs": [], "costs": [], **data}, "upload", fmt="apple-health")

    def watch(self, pid, day="2024-03-01", waves=False, cycle=False):
        """An import with a day of steps; waves: and a recording; cycle: and a cycle record."""
        with dbm.transaction(self.db):
            iid = records.store(self.db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload", fmt="apple-health")
            summary = {"updated": "2024-01-01T00:00:00+00:00", "tz": "UTC", "exercise": [],
                       "metrics": [{"key": "steps", "name": "steps", "unit": "u", "group": "Activity", "pts": [[day, 10]]}],
                       **({"ecg": [{"key": KEY, "start": day}], "ecg_waves": {KEY: {"key": KEY, "samples": [1, 2]}}} if waves else {}),
                       **({"cycle": [{"kind": "flow", "day": day, "value": "light", "app": "a", "source": "b"}]} if cycle else {})}
            watch_store.save_import(self.db, pid, summary, import_id=iid)
        return iid

    def test_the_units_a_hidden_series_was_saved_with_are_never_served(self):
        pid = self.profile()
        for _ in range(2):
            self.store(pid, labs=[{"name": "Glucose", "unit": "mg/dL", "panel": "Chem", "pts": [["2024-01-01T08:00:00", 90]], "txt": []}])
        a, b = records._assemble(self.db, pid)["labs"]
        ka, kb = crossmatch.pair_keys(a, 0, b, 0)
        with dbm.transaction(self.db):   # said to be the same result: the second series' only point shows in the first
            self.db.execute("INSERT INTO same_results(profile_id, pair, a_key, b_key, same, value, at) VALUES(?, ?, ?, ?, 1, ?, 1)",
                            (pid, crossmatch.pair_hash(ka, kb), crypto.enc(ka), crypto.enc(kb), crypto.enc("{}")))
        server, its = both(lambda: records.assemble(self.db, pid))
        self.assertEqual(server["labs"], its["labs"])
        self.assertNotIn(records.LAB_IDS, server)
        self.assertEqual([k for s in server["labs"] for k in s if k.startswith("_")], [])
        records._cache.clear()   # both read them of records kept from a server's reading too (server/series.py's tests do)
        self.assertEqual(records.made(self.db, pid, "units saved with", None, lambda page, ids: [len(x) for x in ids]), [2])

    def test_cycle_records_nested_too_deep(self):
        pid = self.profile()
        cycle_tracking.turn(self.db, pid, True, self.uid)
        iid = self.watch(pid, cycle=True)
        crypto.write_file(cycle_tracking.imported_path(pid, iid), b"[" * 100_000)
        self.assertEqual(both(lambda: cycle_tracking.imported(self.db, pid)), (RecursionError, []))

    def test_a_summary_and_a_list_of_the_deleted_nested_too_deep(self):
        pid = self.profile()
        iid = self.watch(pid)
        with mock.patch.object(watch_store, "_read", side_effect=RecursionError):   # weakened: what a file nested past reading raises
            self.assertEqual(both(lambda: watch_store.shows(pid, iid)), (RecursionError, False))
        with mock.patch.object(dbm, "meta_get", return_value="[" * 100_000):   # weakened: the note as a damaged one reads
            self.assertEqual(both(lambda: watch_keys.deleted(self.db)), (RecursionError, {}))

    def test_a_note_of_the_environment_that_is_no_object(self):
        with mock.patch.object(dbm, "meta_get", return_value="5"):   # weakened: the note as a damaged one reads
            self.assertEqual(both(lambda: settings_import.notice(self.db)), (AttributeError, None))
            self.assertEqual(both(lambda: settings_import.seen(self.db)), (AttributeError, None))

    def test_a_note_of_the_environment_with_another_kind_in_it(self):
        with mock.patch.object(dbm, "meta_get", return_value='{"names": 5, "adjusted": [1]}'):   # weakened: the note as a damaged one reads
            self.assertEqual(both(lambda: settings_import.notice(self.db)), (TypeError, None))

    def test_a_note_of_the_environment_that_is_no_json_or_nested_too_deep(self):
        with mock.patch.object(dbm, "meta_get", return_value="not json"):   # weakened: the note as a damaged one reads
            self.assertEqual(both(lambda: settings_import.seen(self.db)), (json.JSONDecodeError, None))
        with mock.patch.object(dbm, "meta_get", return_value="[" * 100_000):   # weakened: the same
            self.assertEqual(both(lambda: settings_import.notice(self.db)), (RecursionError, None))

    def test_when_the_log_was_last_pruned_is_no_time(self):
        def prune():
            with dbm.transaction(self.db):
                dbm.meta_set(self.db, "activity_pruned", "soon")
                activity._prune_now_and_then(self.db)
        self.assertEqual(both(prune), (ValueError, None))
        dbm.meta_set(self.db, "activity_pruned", None)

    def test_an_edit_and_a_decision_with_something_else_in_them(self):
        pid = self.profile()

        def edit():
            eid = self.db.execute("INSERT INTO edits(profile_id, action, target, target_key, value, at) VALUES(?, 'hide', 'x', 'x', ?, 1)",
                                  (pid, crypto.enc(json.dumps({"was": "text"})))).lastrowid
            return edits.remove(self.db, pid, eid)["was"]
        self.assertEqual(both(edit), ("text", None))

        def decision():
            rid = self.db.execute("INSERT INTO same_results(profile_id, pair, a_key, b_key, same, value, at) VALUES(?, ?, 'a', 'b', 1, ?, 1)",
                                  (pid, "p", crypto.enc(json.dumps({"sides": ["text"]})))).lastrowid
            return crossmatch.remove(self.db, pid, rid)["sides"]
        self.assertEqual(both(decision), (["text"], []))

    def test_a_recording_that_wont_unpack(self):
        pid = self.profile()
        self.watch(pid, waves=True)
        path = os.path.join(watch_store.waves_dir(pid), ecg.file_name(KEY))
        whole = gzip.compress(b"{}")
        crypto.write_file(path, whole[:10] + b"\xff" * 8 + whole[-8:])
        self.assertRaises(zlib.error, gzip.decompress, crypto.read_file(path))
        self.assertEqual(both(lambda: fhir_export._waveform(path)), (zlib.error, None))
        plan = export.plan(self.db, pid)
        server, its = both(lambda: len(b"".join(export.stream(plan, "ada"))) > 0)
        self.assertEqual((server, its), (zlib.error, True))

    def test_a_write_that_fails_at_a_start(self):
        pid = self.profile()
        self.watch(pid, waves=True)
        second = self.watch(pid, "2024-03-02")
        with dbm.transaction(self.db):
            self.db.execute("DELETE FROM imports WHERE id=?", (second,))
        real = crypto.write_file

        def full(path, data):
            if path == watch_store.own_path(pid):
                raise OSError(errno.ENOSPC, "full")
            real(path, data)
        with mock.patch.object(crypto, "write_file", full), self.assertLogs("sanguity", "ERROR"):   # weakened: a full disk's own error
            with phone():
                watch_store.migrate(self.db)
        watch_store._mark(pid, watch_store.STALE + "0a1b2c3d")
        with mock.patch.object(crypto, "write_file", full), self.assertRaises(OSError):   # weakened: the same
            watch_store.migrate(self.db)
        watch_store.migrate(self.db)

    def test_a_recording_that_cant_be_removed(self):
        pid = self.profile()
        self.watch(pid, waves=True)
        real, wave = os.remove, os.path.join(watch_store.waves_dir(pid), ecg.file_name(KEY))

        def no(path):
            if path == wave:
                raise PermissionError(13, "no")
            real(path)
        with mock.patch.object(os, "remove", no), self.assertLogs("sanguity", "ERROR"):   # weakened: one file that can't be removed
            self.assertEqual(both(lambda: watch_store._prune_waves(pid, {})), (PermissionError, None))

    def test_a_dose_of_an_amount_past_any_number(self):
        pid = self.profile()
        sent = {"med_doses": [["2026-12-02T12:00:00Z", "Fictorin", "taken", 10 ** 400, "tablet"]]}
        with mock.patch.object(watch_store, "load", lambda db, pid: sent):   # weakened: a summary the receiver could send
            self.assertEqual(both(lambda: supply.estimate(self.db, pid, date(2026, 12, 3), meds=[], data={})), (OverflowError, {}))

    def test_a_summary_an_undo_set_aside_and_never_committed(self):
        """A server too gives back both (the owner's exception, 2026-12-30); cycle records only where tracking is on."""
        for on, tracking in itertools.product((False, True), repeat=2):
            pid = self.profile()
            cycle_tracking.turn(self.db, pid, True, self.uid)
            iid = self.watch(pid, cycle=True)
            own = os.path.join(watch_store.imports_dir(pid), f"{iid}.json")
            cyc = cycle_tracking.imported_path(pid, iid)
            self.assertTrue(os.path.isfile(cyc))
            os.replace(own, os.path.join(watch_store.imports_dir(pid), f"{watch_store.UNDOING}{iid}-ab12cd34"))
            os.replace(cyc, cyc + watch_store.UNDOING + "ab12cd34")
            if not tracking:   # the note alone: turning it off removes what's set aside itself
                with mock.patch.object(cycle_tracking, "is_on", lambda db, p: False), phone(on):   # weakened: tracking as off, the files left
                    watch_store.migrate(self.db)
            else:
                with phone(on):
                    watch_store.migrate(self.db)
            self.assertEqual((os.path.isfile(own), os.path.isfile(cyc)), (True, tracking), (on, tracking))
            self.assertEqual([n for d in (watch_store.imports_dir(pid), cycle_tracking.imported_dir(pid)) if os.path.isdir(d)
                              for n in os.listdir(d) if watch_store.UNDOING in n], [])

    def test_the_last_imports_undo_on_a_full_disk(self):
        """It only removes files, so there needs to be no room for it."""
        pid = self.profile()
        iid = self.watch(pid)
        real = crypto.seal

        def full(data, *a):
            if data == b"":
                raise OSError(errno.ENOSPC, "full")
            return real(data, *a)
        with mock.patch.object(crypto, "seal", full):   # weakened: no room for the mark
            history.undo(self.db, pid, iid, {"id": self.uid, "username": "unchanged-ada"})
        self.assertFalse(os.path.exists(watch_store.own_path(pid)))


if __name__ == "__main__":
    unittest.main()
