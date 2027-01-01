"""The engine both a server and the phone app run: what only the phone does differently is behind config.PHONE, and a
server's answer is the one it gave before the phone app (0.4.2). Each case is asked both ways.

  python3 tests/test_server_unchanged.py
"""
import atexit, errno, gzip, io, itertools, json, os, queue, shutil, sqlite3, sys, tempfile, threading, unittest, zipfile, zlib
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
                    history, importers, jobs, kinds, main, manage, med_log, med_reminders, med_supply, medications, ocr, phone_damage, profiles as prof,
                    records, routes_meds, sandbox, settings, settings_import, supply, uploads, watch_keys, watch_store)
from server.importers import ccda, epic_mychart, pdf_labs, sanguity   # noqa: E402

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

    def test_an_exports_units_as_seen_arent_a_setting_left_out(self):
        """An upload of an export says that its settings don't come with it, but not for the units its maker saw alone."""
        with tempfile.TemporaryDirectory() as d:
            def said(own):
                files = {}
                for name, text in (("README.txt", "Sanguity export: Made Up\n"), ("settings.json", json.dumps(own)),
                                   ("data.json", json.dumps({"events": [], "details": {}, "labs": [], "costs": []}))):
                    files[name] = os.path.join(d, name)
                    with open(files[name], "w", encoding="utf-8") as f:
                        f.write(text)
                with phone(False):
                    return [w for w in sanguity.parse(files)["warnings"] if "aren't added by an upload" in w]
            self.assertEqual(said({"_format": 1}), [])
            self.assertEqual(said({"_format": 1, "_display": {"units": "si"}}), [])
            self.assertEqual(len(said({"_format": 1, "_display": {"units": "si"}, "tz": "UTC"})), 1)

    def test_an_undated_message_of_a_conversation_whose_listing_is_damaged(self):
        """An Epic export: the whole conversation is there, the short listing of it is no object. Its undated message is left
        out by a server without a word; the phone says that it has no date, and here that nothing else could be read."""
        with tempfile.TemporaryDirectory() as d:
            for listed in (None, [], "made up"):
                files = {}
                for name, v in (("messages/a_messages.json", {"details": {"h1": listed}}),
                                ("messages/messages_long_conversations_full.json",
                                 {"h1": {"users": {"u": {"name": "Q"}}, "messages": [{"body": "made up"}]}})):
                    files[name] = os.path.join(d, os.path.basename(name))
                    with open(files[name], "w", encoding="utf-8") as f:
                        json.dump(v, f)
                self.assertEqual(both(lambda: epic_mychart.parse(files)["data"]["events"]), ([], ValueError), listed)

    def test_a_recording_a_file_holds_packed(self):
        """A server never unpacks what a data.json gives as a recording's packed bytes: the upload is refused."""
        whole = {"key": KEY, "samples": [1, 2]}
        text = ecg.as_text(ecg.pack(whole))
        for on, w, sent in ((False, whole, whole), (True, whole, whole), (False, text, None), (True, text, whole)):
            out = []
            with phone(on):
                importers._waves_apart(out.append, {"watch": {"ecg_waves": {KEY: w}}})
            self.assertEqual([ecg.unpack(raw) for _, _, raw in out], [sent], (on, w))
        with tempfile.TemporaryDirectory() as d:
            for w in (whole, text):
                with open(p := os.path.join(d, "data.json"), "w", encoding="utf-8") as f:
                    json.dump({"events": [], "details": {}, "labs": [], "costs": [], "watch": {"ecg_waves": {KEY: w}}}, f)
                if w is whole:
                    self.assertEqual(importers.in_child("server.importers:read", None, {"data.json": p}, False)["problems"], [])
                else:
                    with self.assertRaises(sandbox.Refused):
                        importers.in_child("server.importers:read", None, {"data.json": p}, False)

    def test_a_lab_report_beside_a_picture(self):
        """Both read the report and say the picture was left. (A server refused the two together before: owner OK 2027-01-02.)"""
        folder = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "quest")
        report = os.path.join(folder, next(n for n in sorted(os.listdir(folder)) if n.endswith(".pdf")))
        with tempfile.TemporaryDirectory() as d:
            with open(photo := os.path.join(d, "photo.jpg"), "wb") as f:
                f.write(b"\xff\xd8\xff" + b"0" * 100)
            files = {"report.pdf": report, "photo.jpg": photo}

            def name(out):
                return out and out["importer"]
            self.assertEqual(both(lambda: name(importers.read(lambda n: None, None, files, False))), ("pdf-labs", "pdf-labs"))
            self.assertEqual(both(lambda: name(importers.read(lambda n: None, "pdf-labs", files, False))), ("pdf-labs", "pdf-labs"))
            self.assertEqual(both(lambda: importers._hit(files, importers.importers(), False)), ((None, None), (pdf_labs, importers.ALONE)))

    def test_an_answer_with_recordings_in_it(self):
        """What a child sends is taken as it was on a server; the phone's reader sends recordings apart or is refused."""
        out = {"data": {"watch": {"ecg_waves": {KEY: "x"}}}}
        with mock.patch.object(sandbox, "run", lambda *a, **kw: out):   # weakened: the answer itself is what's checked
            self.assertEqual(both(lambda: importers.in_child("server.importers:read")), (out, sandbox.Refused))

    def test_an_amount_of_many_decimals(self):
        """A server keeps a schedule's as it was given and a supply's to 4; the phone refuses both."""
        self.assertEqual(both(lambda: med_reminders.amount({"amount": 0.1234567})),
                         ({"amount": 0.1234567, "unit": ""}, med_reminders.ReminderError))
        self.assertEqual(both(lambda: med_supply._amount(0.1234567, "usual_qty")), (0.1235, med_supply.SupplyError))

    def test_what_a_rename_took_along_in_no_form_of_its_own(self):
        rec = {"reminders": [["1", "old", "new"]]}
        self.assertEqual(both(lambda: medications.merged(rec, None)), (rec, {}))

    def test_a_status_that_says_a_medicine_is_over(self):
        """A server reads more words as over than the phone does, and ends the medicine's period by them: an end of the year 1
        is then one."""
        for status in ("Terminated", "Active - on hold", "Expired until Friday"):
            with self.subTest(status):
                self.assertEqual(both(lambda: medications.says_over(status)), (True, False))
                self.assertEqual(both(lambda: medications.given_end({"end": "0001-01-01", "status": status}, {})), ("0001-01-01", None))

    def test_a_builds_warning_taken_out_beside_something_that_is_no_text(self):
        """A read's warnings come from the child process, which is only asked for a list."""
        warnings = ["twice", {"made": "up"}, "twice", ["x"], "once"]
        for built in (["twice", "once"], ["twice", ["x"], "absent"]):
            left = list(warnings)
            for w in built:
                if w in left:
                    left.remove(w)
            self.assertEqual(both(lambda: jobs._without(warnings, built)), (left, left), built)

    def test_the_phones_temporary_folder_is_no_setting_of_a_server(self):
        """Set on the command line it's as unknown as any name that never was; PORT, the container's own, is said to be that."""
        said = []
        for name in ("TMPDIR", "NEVER_WAS", "PORT"):
            with self.assertRaises(SystemExit) as e:
                manage._config_set(None, name, "x")
            said.append(str(e.exception).replace(name, "X"))
        self.assertEqual(said[0], said[1])
        self.assertIn("no server setting called", said[0])
        self.assertIn("the container's own", said[2])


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
                raise OSError(errno.EIO, "failed")   # (for want of room alone it goes on: test_watch_store)
            real(path, data)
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
        with mock.patch.object(os, "remove", no):   # weakened: one file that can't be removed
            self.assertEqual(both(lambda: watch_store._prune_waves(pid, {})), (PermissionError, None))

    def test_a_phones_start_with_no_room_for_the_merged_file(self):
        """It says so and goes on, where a server's stops (above)."""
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
        with mock.patch.object(crypto, "write_file", full), self.assertLogs("sanguity", "ERROR"), phone():   # weakened: a full disk's own error
            watch_store.migrate(self.db)
        watch_store.migrate(self.db)

    def test_a_recording_a_phone_cant_remove(self):
        pid = self.profile()
        self.watch(pid, waves=True)
        real, wave = os.remove, os.path.join(watch_store.waves_dir(pid), ecg.file_name(KEY))

        def no(path):
            if path == wave:
                raise PermissionError(13, "no")
            real(path)
        with mock.patch.object(os, "remove", no), self.assertLogs("sanguity", "ERROR"), phone():   # weakened: one file that can't be removed
            self.assertIsNone(watch_store._prune_waves(pid, {}))
        self.assertTrue(os.path.exists(wave))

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

    def line(self, pid, body=None, **more):
        """A schedule line's row as stored; body: what's there in place of a good one; more: over a good line's fields."""
        good = {"med": "fictorin", "name": "Fictorin", "times": ["08:00"], "days": ["mo"], "from": "2026-01-01", "tz": "UTC"}
        return self.db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'ada', 1)",
                               (pid, body or med_reminders._enc({**good, **more}))).lastrowid

    def undecryptable(self):
        """A line's body as sealed, with four characters of it changed."""
        sealed = med_reminders._enc({"med": "fictorin"})
        return sealed[:-12] + ("BBBB" if sealed[-12:-8] == "AAAA" else "AAAA") + sealed[-8:]

    def test_a_schedule_line_that_cant_be_read_or_is_odd(self):
        pid, odd = self.profile(), self.profile()
        good, _ = self.line(pid), self.line(pid, self.undecryptable())
        self.assertEqual(both(lambda: [x["id"] for x in med_reminders.listing(self.db, pid)]), (crypto.KeyError_, [good]))
        self.line(odd, times=["8:00"])
        self.assertEqual(both(lambda: [x["times"] for x in med_reminders.listing(self.db, odd)]), ([["8:00"]], []))

    def test_a_line_that_cant_be_read_being_removed(self):
        def remove():
            rid = self.line(self.profile(), self.undecryptable())
            try:
                with dbm.transaction(self.db):
                    out = med_reminders.remove(self.db, self.db.execute("SELECT profile_id FROM med_reminders WHERE id=?", (rid,)).fetchone()[0], rid)
            except crypto.KeyError_ as e:
                out = type(e)
            return out, self.db.execute("SELECT COUNT(*) FROM med_reminders WHERE id=?", (rid,)).fetchone()[0]
        self.assertEqual(both(remove), ((crypto.KeyError_, 1), ({}, 0)))

    def test_a_rename_beside_a_damaged_row(self):
        """A server's fails and leaves everything as it was, or passes a key that's no text as before."""
        def rename(pid):
            def stored():
                return [r["body"] for r in self.db.execute("SELECT body FROM med_reminders WHERE profile_id=? ORDER BY id", (pid,))]
            was = stored()
            try:
                with dbm.transaction(self.db):
                    moved = medications._move(self.db, pid, {"fictorin": {"key": "madeupol", "name": "Madeupol"}})
            except Exception as e:   # weakened: which error is what's compared
                return type(e), stored() == was
            return len(moved.get("reminders", ())), stored() == was
        for damaged, want in (({"body": self.undecryptable()}, ((crypto.KeyError_, True), (1, False))),
                              ({"med": 5}, ((1, False), (0, True)))):   # (the server's has moved the good one before the phone's turn)
            with self.subTest(damaged):
                pid = self.profile()
                self.line(pid)
                self.line(pid, **damaged)
                self.assertEqual(both(lambda: rename(pid)), want)

    def test_what_a_file_brought(self):
        """A server's lists don't say which doses and lines no account here made."""
        pid = self.profile()
        self.line(pid)
        self.db.execute("INSERT INTO med_doses(profile_id, body, created_name, created) VALUES(?, ?, 'ada', 1)",
                        (pid, med_log._enc({"med": "fictorin", "t": "2026-01-05T08:00", "status": "taken"})))
        for listing in (med_log.listing, med_reminders.listing):
            with self.subTest(listing.__module__):
                self.assertEqual(both(lambda: [x.get("filed") for x in listing(self.db, pid)]), ([None], [True]))

    def test_the_zone_of_a_new_line_with_none_chosen(self):
        with mock.patch.dict(os.environ, {"TZ": "Pacific/Auckland"}):
            self.assertEqual(both(lambda: routes_meds._zone(self.db, {"id": self.uid}, None)), ("UTC", "Pacific/Auckland"))

    def test_an_exports_settings_carry_the_units_its_maker_sees(self):
        """Agreed for a server too: beside the profile's settings, "_display" with the units of whoever makes the export,
        where they chose any; alone it's still no setting of the profile's."""
        pid = self.profile()

        def made(reader):
            z = zipfile.ZipFile(io.BytesIO(b"".join(export.stream(export.plan(self.db, pid, reader=reader), "ada"))))
            return json.loads(z.read("settings.json")), "(none set: all at their defaults)" in z.read("README.txt").decode()
        self.assertEqual(both(lambda: made(self.uid)), (({"_format": settings.FORMAT}, True),) * 2)
        units = {**settings.SETTINGS["units"].default, "weight": "lb"}
        settings.put(self.db, "units", units, "user", uid=self.uid)
        self.addCleanup(settings.clear, self.db, ["units"], "user", uid=self.uid)
        self.assertEqual(both(lambda: made(self.uid)), (({"_format": settings.FORMAT, "_display": {"units": units}}, True),) * 2)
        self.assertEqual(both(lambda: made(None)), (({"_format": settings.FORMAT}, True),) * 2)

    def job(self, state="queued"):
        """(profile, upload of two files, job). Written as a row: submit() would hand it to the running worker."""
        pid = self.profile()
        with dbm.transaction(self.db):
            up = uploads.create(self.db, pid, self.uid)
        for name in ("a.txt", "b.pdf"):
            uploads.add_file(self.db, pid, up, name, io.BytesIO(b"made up"))
        uploads.finish(self.db, pid, up)
        jid = self.db.execute("INSERT INTO jobs(profile_id, upload_id, created_by, state, created) VALUES(?, ?, ?, ?, 1)",
                              (pid, up, self.uid, state)).lastrowid
        return pid, up, jid

    def state(self, table, row):
        return self.db.execute(f"SELECT state FROM {table} WHERE id=?", (row,)).fetchone()[0]

    def test_a_job_that_raises_isnt_tried_again(self):
        def tries():
            q, ran = queue.Queue(), []

            def run(jid):
                ran.append(jid)
                raise OSError(errno.ENOSPC, "full")
            stop = threading.Timer(0.5, q.put, [None])
            q.put(1)
            failing = mock.patch.object(jobs, "run", run)   # weakened: a failure that can't be recorded
            soon = mock.patch.object(jobs, "AGAIN", 0.01)   # weakened: a short wait
            with failing, soon, self.assertLogs("sanguity.jobs", "ERROR"):
                stop.start()
                jobs._work(q)
            return min(len(ran), 2)
        self.assertEqual(both(tries), (1, 2))

    def test_a_job_that_a_full_phone_stopped(self):
        """On a phone its page says that it failed, though that can't be saved; a server holds nothing, nor a phone for another error."""
        from server import phone_add   # (a server runs none of it)
        def held(e):
            q = queue.Queue()

            def run(jid):
                raise e
            stop = threading.Timer(0.3, q.put, [None])
            q.put(1)
            # weakened: a failure that can't be recorded, and none held yet
            with mock.patch.object(jobs, "run", run), mock.patch.dict(jobs._held, clear=True), self.assertLogs("sanguity.jobs", "ERROR"):
                stop.start()
                jobs._work(q)
                return dict(jobs._held)
        behind = RuntimeError("made up")
        behind.__cause__ = OSError(errno.ENOSPC, "full")
        why = phone_add.FULL_SAID
        for e, phones in ((behind.__cause__, {1: why}), (behind, {1: why}), (RuntimeError("made up"), {})):
            with self.subTest(repr(e)):
                self.assertEqual(both(lambda: held(e)), ({}, phones))

    def test_why_a_job_failed_beside_something_damaged(self):
        """A phone says that, where it's what stopped it; never of a reason the importer gave, of its reader, or with nothing damaged."""
        pid, said = self.profile(), "Made up: something is damaged."
        stopped = "The importer stopped with an error while reading these files. Nothing was saved."
        for e, damage, db, phones in ((RuntimeError("x"), said, self.db, said), (RuntimeError("x"), None, self.db, stopped), (RuntimeError("x"), said, None, stopped),
                                      (jobs.Failed("Made up."), said, self.db, "Made up. Nothing was saved."), (sandbox.Crashed("x"), said, self.db, None)):
            with self.subTest(repr(e), damage=damage), mock.patch.object(phone_damage, "not_added", lambda *a: damage):   # weakened: whether it's damage
                server, there = both(lambda: jobs._explain(e, None, db, pid))
                self.assertNotIn(said, server)
                self.assertTrue(server.endswith("Nothing was saved." if isinstance(e, jobs.Failed) else " The details are in the app's log."), server)
                self.assertEqual(there, phones) if phones else self.assertNotIn(said, there)

    def test_medications_beside_a_value_that_cant_be_read(self):
        """A phone asks again of what can be read; a server's error is raised as ever, and so is a phone's of another kind."""
        pid = self.profile()

        def asked(e):
            def whole(db, pid, but=(), given=None):
                if db is self.db:
                    raise e
                return "the rest", but
            with mock.patch.object(medications, "_whole", whole):   # weakened: a value that can't be read
                return medications.whole(self.db, pid, but=(7,))
        self.assertEqual(both(lambda: asked(ValueError("made up"))), (ValueError, ("the rest", (7,))))
        self.assertEqual(both(lambda: asked(sqlite3.OperationalError("made up"))), (sqlite3.OperationalError,) * 2)

    def test_the_words_of_a_scan_that_cant_be_opened(self):
        torn = crypto.enc("made up")[:-8]
        server, there = both(lambda: ocr._body(torn))
        self.assertTrue(isinstance(server, type) and issubclass(server, Exception), server)
        self.assertEqual(there, "")
        self.assertEqual(both(lambda: ocr._body(crypto.enc("made up"))), ("made up",) * 2)

    def test_a_job_left_running_isnt_taken_up_again(self):
        def taken():
            jid = self.job("running")[2]
            jobs.run(jid)
            return self.state("jobs", jid)
        self.assertEqual(both(taken), ("running", "failed"))

    def test_a_full_disk_while_a_jobs_end_is_saved(self):
        """SQLite rolls all of the transaction back by itself: the job is still marked failed and its upload discarded, and
        the log has the disk's error, not that of a savepoint that's gone."""
        said = "database or disk is full"

        def raises(db, pid, up, made):
            raise jobs.Failed("Made up.")

        def aside(db, pid, up, made):
            e = jobs.Failed("Made up.")
            e.aside = made
            raise e

        def taking(db, pid, up, made):
            with dbm.transaction(db):
                jobs._set_aside(db, pid, self.jid, up, made, ["b.pdf"], take=True)

        for what, read, broken in (("_take_upload", raises, "take_out"), ("_failed_aside", aside, "ready_in"),
                                   ("_set_aside", taking, "take_out")):
            with self.subTest(what):
                pid, up, self.jid = self.job()
                real, fails = getattr(uploads, broken), [True]

                def full(db, *a, **kw):
                    if not fails:
                        return real(db, *a, **kw)
                    fails.clear()
                    db.execute("ROLLBACK")
                    raise sqlite3.OperationalError(said)

                def reading(db, j, options=None):
                    made = jobs._copy_aside(db, j, ["b.pdf"])[0]
                    read(db, pid, up, made)
                reads = mock.patch.object(jobs, "_import", reading)   # weakened: the read, up to where the disk is full
                with reads, mock.patch.object(uploads, broken, full), self.assertLogs("sanguity.jobs", "ERROR") as log:   # weakened: a full disk at one write
                    jobs.run(self.jid)
                self.assertEqual(fails, [])
                self.assertEqual((self.state("jobs", self.jid), self.state("uploads", up)), ("failed", "discarded"))
                errors = [str(r.exc_info[1]) for r in log.records if r.exc_info]
                self.assertIn(said, errors)
                self.assertEqual([x for x in errors if "savepoint" in x], [])


if __name__ == "__main__":
    unittest.main()
