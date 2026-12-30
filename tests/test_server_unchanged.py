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
                    history, importers, jobs, kinds, main, profiles as prof, records, sandbox, settings_import, supply,
                    watch_keys, watch_store)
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
        """The phone reads the report and says the picture was left; a server knows no importer for the two together."""
        folder = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "quest")
        report = os.path.join(folder, next(n for n in sorted(os.listdir(folder)) if n.endswith(".pdf")))
        with tempfile.TemporaryDirectory() as d:
            with open(photo := os.path.join(d, "photo.jpg"), "wb") as f:
                f.write(b"\xff\xd8\xff" + b"0" * 100)
            files = {"report.pdf": report, "photo.jpg": photo}

            def name(out):
                return out and out["importer"]
            self.assertEqual(both(lambda: name(importers.read(lambda n: None, None, files, False))), (None, "pdf-labs"))
            self.assertEqual(both(lambda: name(importers.read(lambda n: None, "pdf-labs", files, False))), (ValueError, "pdf-labs"))
            self.assertEqual(both(lambda: importers._hit(files, importers.importers(), False)), ((None, None), (pdf_labs, importers.ALONE)))

    def test_an_answer_with_recordings_in_it(self):
        """What a child sends is taken as it was on a server; the phone's reader sends recordings apart or is refused."""
        out = {"data": {"watch": {"ecg_waves": {KEY: "x"}}}}
        with mock.patch.object(sandbox, "run", lambda *a, **kw: out):   # weakened: the answer itself is what's checked
            self.assertEqual(both(lambda: importers.in_child("server.importers:read")), (out, sandbox.Refused))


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

    def test_a_recording_that_wont_unpack(self):
        pid = self.profile()
        self.watch(pid, waves=True)
        path = os.path.join(watch_store.waves_dir(pid), ecg.file_name(KEY))
        whole = gzip.compress(b"{}")
        crypto.write_file(path, whole[:10] + b"\xff" * 8 + whole[-8:])
        self.assertRaises(zlib.error, gzip.decompress, crypto.read_file(path))
        self.assertEqual(both(lambda: fhir_export._waveform(path)), (zlib.error, None))


if __name__ == "__main__":
    unittest.main()
