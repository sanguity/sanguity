#!/usr/bin/env python3
"""The install says whether it is ready for 0.5.0 (server/ready.py): a row in meta, removed as a start's repairs begin
and written once all have run, says what is still owed and what was left as it can't be read or joined. The row, python
-m server.manage version and Settings → Install → About say the same. Fictional data only.

  python3 tests/test_ready.py
"""
import ast, contextlib, errno, glob, inspect, io, json, logging, os, shutil, sys, tempfile, textwrap, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-ready-test-")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_BUILD=os.path.join(TMP, "no-build"), SANGUITY_BACKUPS=os.path.join(TMP, "backups"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("data", "records", "backups", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, backup, config, crypto, cycle_tracking, db as dbm, edits, main, manage, medications,   # noqa: E402
                    milestones, profiles as prof, ready, records, repairs, route_policy, settings, sync, uploads)

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = "an admin of the fictional install"
YES, UNKNOWN = "Ready for 0.5.0: yes", "Ready for 0.5.0: not known: start this version once"

# what a start calls that repairs nothing an older version left, each with why
NOT_REPAIRS = {
    "dbm.init": "the schema's steps: 0.5.0 asks the schema's version itself", "dbm.connect": "opens the database",
    "demo.check_install": "reads: demo mode only on an install that holds nothing but the demo",
    "ready.begin": "takes the row away", "db.close": "closes the database",
    "background_workers": "names the workers", "w.start": "the workers: what they do, a running app does bit by bit",
    "atrest.check_key": "reads the key, or makes a new install's",
    "atrest.load_pepper": "reads the pepper, or makes a new install's",
    "atrest.repair_state": "says what seal_everything left",
    "restart_settings.take_late": "the settings file, not the database: 0.5.0 reads it as it is",
    "restart_settings.log_start": "logs a start that fell back to earlier settings",
    "prof.sweep": "folders of deleted profiles: every start's housekeeping",
    "prof.sweep_imported": "folders no import is loaded from: every start's housekeeping",
    "prof.bootstrap": "a first start's profile from the setup build",
    "prof.sync_build": "the setup build loaded again when it changed",
    "settings.kept_record_names_said": "words", "edits.leftover_corrections": "words", "dbm.meta_get": "reads",
    "cycle_tracking.forget_done": "a deletion the receiver has done: at every start and as it happens",
    "watch_keys.publish": "writes the receiver's file from the database",
    "uploads.cleanup": "uploads never finished: every start's housekeeping",
    "uploads.sweep_plain": "the temporary folder",
    "jobs.recover": "jobs the last stop interrupted", "jobs.sweep_waiting": "reviews nobody confirmed",
    "log.exception": "words", "print": "words",
    "journal_photos.sweep_all": "photos never saved: every start's housekeeping",
    "insurance.sweep_all": "photos never saved: every start's housekeeping",
    "backup_jobs.recover": "runs the last stop interrupted", "offsite_jobs.recover": "runs the last stop interrupted",
    "updater.at_start": "an update's end", "ocr.recover": "readings the last stop interrupted",
    "dbm.transaction": "opens a transaction",
    "accounts.end_lost_access": "access that ended: also done as each change is made",
    "demo.on_start": "demo mode's own accounts and profile",
    "_setup_code": "the first account's code", "db.execute": "asks whether there is an account",
    "updates.seen": "the version a new install starts on",
    "ready.note": "writes the row",
    # the phone's own steps: none run on a server, but for may (always yes there) and end_lost_access (noted above)
    "may": "asks whether a phone's database is sound enough to delete by",
    "phone_damage.empty_log": "a phone's: the database's log, after a profile was removed",
    "phone.follow_folder": "a phone's: the paths kept, made to follow a data folder that moved",
    "watch_store.cut_short": "a phone's: what an undo or a save cut short left, at every start that may not delete",
    "phone.on_start": "a phone's built-in person",
    "end_lost_access": "runs accounts.end_lost_access, below",
}


def start():
    """A whole start of the app as a new process: what it printed and logged."""
    out = io.StringIO()
    repairs.forget()
    handler = logging.StreamHandler(out)
    logging.getLogger().addHandler(handler)
    try:
        with contextlib.redirect_stdout(out), TestClient(main.app, base_url="http://testserver"):
            pass
    finally:
        logging.getLogger().removeHandler(handler)
    return out.getvalue()


def command(*argv):
    """What a server.manage command shows: its output and what it says beside it."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        manage.run(list(argv))
    return out.getvalue()


def damaged(text):
    """text sealed, then changed: it fails its check."""
    v = crypto.enc(text)
    return v[:-8] + ("A" * 8 if v[-8:] != "A" * 8 else "B" * 8)


class Ready(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(config.DATA_DIR)
        os.makedirs(config.DATA_DIR)
        for f in glob.glob(os.path.join(config.BACKUP_DIR, "*")):
            os.remove(f)
        repairs.forget()

    def open(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        return db

    def row(self):
        v = dbm.meta_get(self.open(), "ready_for_0.5.0")
        return v and json.loads(v)

    def old(self, steps):
        """An install as a version with that many schema steps left it: a profile with a visit, a folder of its own."""
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:steps]):   # weakened: builds an old database; SCHEMA itself isn't tested
            dbm.init()
        db = dbm.connect()
        db.execute("INSERT INTO profiles(id, name, created) VALUES(1, 'Ada (fictional)', 0)")
        db.execute("INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, 1, 0, 'upload', 'csv')")
        db.execute("INSERT INTO events(profile_id, import_id, body) VALUES(1, 1, ?)",
                   (json.dumps({"id": 1, "t": "2025-03-04T09:00:00", "k": "visit", "title": "Visit", "key": "fhir:Encounter/1"}),))
        db.close()
        os.makedirs(prof.profile_dir(1))
        with open(os.path.join(prof.profile_dir(1), "settings.json"), "w") as f:
            f.write("{}")

    def test_fresh_install_is_ready(self):
        start()
        self.assertEqual(self.row(), {"schema": len(dbm.SCHEMA), "owed": [], "left": {}, "background": {"documents": 0}, "by": "0.4.2"})
        self.assertEqual(command("version").splitlines()[1], YES)

    def test_old_install_is_ready_after_one_start(self):
        for steps in (12, 39, 43, 44, 77):
            with self.subTest(steps=steps):
                self.setUp()
                self.old(steps)
                self.assertEqual(command("version").splitlines()[1], UNKNOWN)
                dbm.init()   # the steps alone, as a server.manage command runs them
                self.assertEqual(command("version").splitlines()[1], UNKNOWN)
                start()
                self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {}))
                self.assertEqual(command("version").splitlines()[1], YES)

    def test_each_repair_owed_is_named(self):
        start()
        db = self.open()
        pid = prof.create_profile(db, "Ada (fictional)")
        self.assertEqual(ready.look(db)["owed"], [])
        home = prof.profile_dir(pid)

        def meta(k, v):
            was = dbm.meta_get(db, k)
            dbm.meta_set(db, k, v)
            return lambda: dbm.meta_set(db, k, was)

        def file(name):
            path = os.path.join(home, name)
            open(path, "w").close()
            return lambda: os.remove(path)

        def row(table, sql):
            n = db.execute(sql, (pid,)).lastrowid
            return lambda: db.execute(f"DELETE FROM {table} WHERE rowid=?", (n,))

        def event():
            back = row("imports", "INSERT INTO imports(profile_id, at, origin, format) VALUES(?, 0, 'upload', 'csv')")
            db.execute("INSERT INTO events(profile_id, import_id, body) SELECT profile_id, id, '{}' FROM imports")
            return back   # (its events go with it)

        cases = (   # (the name owed, what this start did that is taken as not done yet, what is there to do)
            ("profile numbers", (), lambda: meta("profiles.uncounted", "1")),
            ("environment settings", (), lambda: meta("settings.taken_from_environment", None)),
            ("encryption", ("atrest.seal",), lambda: lambda: None),   # (it has no mark: every start does it)
            ("record keys", (records.HASHES, records.MERGE), event),
            ("record keys", (records.REKEY,), lambda: meta(records.STAMPED_KEYS, "1")),
            ("record keys", (records.MERGE,), lambda: meta(records.COPIES, "1")),
            ("medication keys", ("medications.rekey",), lambda: meta(medications.OLD_KEYS, None)),
            ("lab name matches", ("labmap.scope",), lambda: meta("labmaps_scope", "1")),
            ("lab result keys", (sync.KEYS_REPAIR,), lambda: meta("labitem_keys", "1")),
            ("records files", ("profiles.files",), lambda: file("data.json")),
            ("settings files", ("settings.files",), lambda: file("settings.json")),
            ("lab range limits", ("records.edges",), lambda: meta("lab_edges_kept", None)),
            ("watch data", (), lambda: meta("watch.typed", None)),
            ("connected sources", (), lambda: meta("connected_sources.kept", None)),
            ("lab names", ("settings.lab_names",), lambda: meta("labNicknames.kept", None)),
            ("key documents", ("doccat.keydocs",), lambda: meta("keydocs_moved", "1")),
            ("corrections", ("edits.corrections",), lambda: meta(edits.MIGRATED, None)),
            ("milestones", ("milestones",), lambda: meta(milestones.MIGRATED, None)),
            ("uploaded exports", ("export.strip",),
             lambda: row("uploads", "INSERT INTO uploads(profile_id, state, manifest, created) VALUES(?, 'ready', '', 0)")),
            ("uploaded health data", ("cycle.strip",), lambda: meta(cycle_tracking.STRIPPED, "3:1")),
            ("uploaded health data", ("cycle.notes",), lambda: meta(cycle_tracking.OWED, crypto.enc(json.dumps({pid: None})))),
            ("uploaded health data", (), lambda: meta(cycle_tracking.RESTORED, crypto.enc(json.dumps([pid])))),
        )
        for name, untried, make in cases:
            with self.subTest(name, untried=untried):
                kept = dict(repairs._tried)
                undo = make()
                for k in [k for k in repairs._tried if k[1] in untried]:
                    del repairs._tried[k]
                self.assertEqual(ready.look(db)["owed"], [name])
                ready.note(db)
                self.assertEqual(ready.words(ready.read(db)), f"Ready for 0.5.0: no: {name}")
                undo()
                repairs._tried.update(kept)
                self.assertEqual(ready.look(db)["owed"], [])
        self.assertEqual({c[0] for c in cases}, set(ready.REPAIRS), "every repair is owed here once")

    @staticmethod
    def steps(source):
        """What main.lifespan's source calls from dbm.init() to its yield, in its order. What a phone's step() or
        clean_up() is given to run (a server runs it as it is) counts as called."""
        def called(c):
            name = ast.unparse(c.func)
            if name not in ("step", "phone.clean_up"):
                return name
            return None if isinstance(c.args[0], ast.Lambda) else ast.unparse(c.args[0])   # (a lambda's calls are walked themselves)
        calls = sorted((c.lineno, c.col_offset, called(c)) for c in ast.walk(ast.parse(source))
                       if isinstance(c, ast.Call) and not isinstance(getattr(c.func, "value", None), ast.Call)   # (not a result's own)
                       and called(c))
        end = next(y.lineno for y in ast.walk(ast.parse(source)) if isinstance(y, ast.Yield))
        names = [name for line, _, name in calls if line < end]
        return names[names.index("dbm.init"):]

    def test_every_repair_of_the_start_is_known(self):
        """A step added anywhere in the start has its line in ready.REPAIRS, or here with why it's none; the row is
        written after the last of them."""
        source = textwrap.dedent(inspect.getsource(main.lifespan))
        calls, ours = self.steps(source), {step for steps, _ in ready.REPAIRS.values() for step in steps}
        known = ours | set(NOT_REPAIRS)
        self.assertEqual(sorted(set(calls) - known), [], "neither a repair ready.py knows nor known as none")
        self.assertEqual(sorted(known - set(calls)), [], "named, but the start doesn't call it")
        self.assertEqual(ours & set(NOT_REPAIRS), set())
        self.assertEqual(calls[calls.index("ready.note"):], ["ready.note", "db.close", "background_workers", "w.start"])
        lines = source.splitlines()
        for where in ("dbm.init()", "db = dbm.connect()", "step(prof.check_folders, db)", "workers = background_workers()"):
            with self.subTest("a step nobody named", before=where):
                n = next(n for n, line in enumerate(lines) if line.strip().startswith(where)) + (where == "dbm.init()")
                pad = lines[n][:len(lines[n]) - len(lines[n].lstrip())]
                planted = "\n".join([*lines[:n], pad + "records.mend(db)", *lines[n:]])
                self.assertEqual(set(self.steps(planted)) - known, {"records.mend"})

    # ---------------------------------------------------------------- a deletion still to be finished

    def deleted(self, aside=False):
        """A profile whose uploaded health data is to be written again without some of it, not done yet; aside: only
        what a restore set aside is. -> the database, the profile, the upload"""
        self.setUp()
        start()
        db = self.open()
        pid = prof.create_profile(db, "Ada (fictional)")
        with dbm.transaction(db):
            cycle_tracking.turn(db, pid, True, None)
        up = uploads.create(db, pid, None)
        uploads.add_file(db, pid, up, "apple_health_export/export.xml", io.BytesIO(
            b'<?xml version="1.0"?>\n<HealthData>\n <Record type="HKCategoryTypeIdentifierMenstrualFlow"/>\n</HealthData>\n'))
        uploads.finish(db, pid, up, unzip=False)
        with dbm.transaction(db):
            cycle_tracking.turn(db, pid, False, None)
        if aside:
            old = os.path.join(config.DATA_DIR, "before-restore-20260101-000000")
            shutil.copytree(os.path.join(config.DATA_DIR, "profiles"), os.path.join(old, "profiles"))
            db.execute("VACUUM INTO ?", (os.path.join(old, "sanguity.db"),))
            db.execute("DELETE FROM uploads")
        return db, pid, up

    def test_a_deletion_with_no_room_isnt_ready_until_there_is(self):
        full = OSError(errno.ENOSPC, "No space left on device")
        for aside in (False, True):
            with self.subTest(aside=aside):
                db, _, _ = self.deleted(aside)
                for _ in range(2):
                    with mock.patch.object(uploads, "rewrite_file", side_effect=full):   # weakened: a full disk, as the child says it
                        start()
                    self.assertEqual((self.row()["owed"], self.row()["left"]), (["uploaded health data"], {}))
                    for word in ("cycle", "delet", "Ada"):
                        self.assertNotIn(word, json.dumps(self.row()))
                start()
                self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {}))
                self.assertIsNone(dbm.meta_get(db, cycle_tracking.OWED))

    def review(self, db, pid, up):
        """A review waiting to be confirmed, a visit and one record the deletion covers. -> its file"""
        jid = db.execute("""INSERT INTO jobs(profile_id, upload_id, state, importer, created, summary)
                            VALUES(?, ?, 'preview', 'apple-health', 0, ?)""",
                         (pid, up, crypto.enc(json.dumps({"counts": {"cycle": 1, "events": 1}})))).lastrowid
        with dbm.transaction(db):   # (asked once it was there)
            cycle_tracking.turn(db, pid, True, None)
            cycle_tracking.turn(db, pid, False, None)
        path = main.jobs.preview_path(pid, jid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, json.dumps({"data": {"events": [{"id": 1, "t": "2025-03-04", "k": "visit", "title": "Visit"}]},
                                            "watch": {"cycle": [{"kind": "flow"}]}}).encode())
        return path

    def test_a_review_with_no_room_to_write_it_isnt_ready_until_there_is(self):
        db, pid, up = self.deleted()
        path, write = self.review(db, pid, up), crypto.write_file
        before = crypto.read_file(path)

        def full(to, data):
            if to == path:
                raise OSError(errno.ENOSPC, "No space left on device")
            write(to, data)
        for _ in range(2):
            with mock.patch.object(crypto, "write_file", full):   # weakened: a full disk, for this file alone
                start()
            self.assertEqual((self.row()["owed"], self.row()["left"]), (["uploaded health data"], {}))
            self.assertEqual(crypto.read_file(path), before)
        start()
        self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {}))
        self.assertEqual(json.loads(crypto.read_file(path))["watch"], {})

    def test_a_review_that_cant_be_read_is_left(self):
        db, pid, up = self.deleted()
        path = self.review(db, pid, up)
        with open(path, "r+b") as f:
            f.seek(-4, os.SEEK_END)
            f.write(bytes(4))
        start()
        self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {"uploaded health data": 1}))
        self.assertTrue(dbm.meta_get(db, cycle_tracking.OWED), "not said to be done")

    def test_a_deletion_of_what_cant_be_read_doesnt_block(self):
        db, _, up = self.deleted()
        db.execute("UPDATE uploads SET manifest=? WHERE id=?", (damaged("[]"), up))
        for _ in range(2):
            start()
            self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {"uploaded exports": 1, "uploaded health data": 1}))
        self.assertTrue(dbm.meta_get(db, cycle_tracking.OWED), "kept, for 0.5.0 to carry on")

    # ---------------------------------------------------------------- what is passed over is counted

    def test_a_connections_store_that_cant_be_read_stops_no_start(self):
        self.old(77)
        start()
        db = self.open()
        with dbm.transaction(db):
            cid = db.execute("""INSERT INTO connections(profile_id, source, issuer, fhir_base, state, created)
                VALUES(1, 'Fictional', 'https://a.example/fhir', 'https://a.example/fhir', 'active', 0)""").lastrowid
        sync._save_store(1, cid, {"resources": {}})
        path = sync.store_path(1, cid)
        with open(path, "rb") as f:
            whole = f.read()
        dbm.meta_set(db, sync.KEYS_TO_GIVE, "1")
        cut = json.dumps({"resources": {"Patient/1": {}}})[:-4]
        for how in ("cut", "damaged", "not what a store is", "half written"):
            with self.subTest(how):
                if how in ("cut", "damaged"):
                    with open(path, "wb") as f:
                        f.write(whole[:-5] if how == "cut" else whole[:-5] + bytes(5))
                else:
                    crypto.write_file(path, b"[]" if how.startswith("not") else cut.encode())
                for _ in range(2):   # counted as long as it is so
                    start()
                    self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {"lab result keys": 1}))
        with open(path, "wb") as f:
            f.write(whole)
        start()
        self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {}))
        self.assertIsNone(dbm.meta_get(db, sync.KEYS_TO_GIVE))

    def test_what_a_repair_done_once_passes_over_is_counted(self):
        self.old(77)
        start()
        db = self.open()
        seal = (1, damaged('{"Zanthorium": "Z"}'))
        db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('labNicknames', ?, ?, 0)", seal)
        db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('keyDocs', ?, ?, 0)", seal)
        db.execute("UPDATE events SET body=?, detail=?", (crypto.enc('{"k": "labitem", "key": "x"}'), damaged("{}")))
        sid = db.execute("INSERT INTO series(profile_id, import_id, body, key_hash) VALUES(1, 1, ?, 'x')", (crypto.enc("{}"),)).lastrowid
        db.execute("INSERT INTO results(profile_id, import_id, series_id, body) VALUES(1, 1, ?, ?)", (sid, crypto.enc("[]")))
        for mark, v in ((settings.NAMES_KEPT, None), (records.EDGES, None), ("keydocs_moved", "1")):
            dbm.meta_set(db, mark, v)
        said = start()
        self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {"lab range limits": 1, "lab names": 1, "key documents": 1}))
        self.assertNotIn("Zanthorium", said)

    def test_a_restore_under_way_isnt_known(self):
        start()
        self.assertEqual(command("version").splitlines()[1], YES)
        path = os.path.join(config.DATA_DIR, backup.UNDER_WAY)
        for text in ('{"backup": "x", "aside": "gone", "existed": [], "moved": []}', "cut"):
            with open(path, "w") as f:
                f.write(text)
            self.assertEqual(command("version").splitlines()[1], UNKNOWN)
            self.assertTrue(os.path.exists(path), "only looked at")
        os.remove(path)
        self.assertEqual(command("version").splitlines()[1], YES)

    def test_unreadable_record_doesnt_block(self):
        self.old(77)
        db = self.open()
        start()
        db.execute("UPDATE events SET body=?, key_hash=NULL", (damaged("{}"),))
        start()
        self.assertEqual((self.row()["owed"], self.row()["left"]), ([], {"record keys": 1}))
        self.assertEqual(ready.words(self.row()), YES)
        self.assertEqual(ready.words(self.row(), counts=True), YES + ". Left as they were: record keys (1)")

    def test_document_hashes_dont_block(self):
        self.old(77)
        db = self.open()
        start()
        db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('d1', 1, ?, 'pdf')", (crypto.enc("/nowhere"),))
        start()
        self.assertEqual((self.row()["owed"], self.row()["background"]), ([], {"documents": 1}))
        self.assertEqual(ready.words(self.row()), YES)

    def test_restore_of_an_older_backup_isnt_ready_until_started(self):
        for made in ("by an older version", "by this one, when it was ready"):
            with self.subTest(made):
                self.setUp()
                self.old(43)
                if made.startswith("by this"):
                    start()
                    self.assertTrue(self.row())
                backup.create()
                name, = [f for f in os.listdir(config.BACKUP_DIR) if f.endswith(".tar.gz")]
                start()
                self.assertEqual(command("version").splitlines()[1], YES)
                command("restore", os.path.join(config.BACKUP_DIR, name), "--yes")
                self.assertIsNone(self.row())
                self.assertEqual(command("version").splitlines()[1], UNKNOWN)
                start()
                self.assertEqual(command("version").splitlines()[1], YES)

    def test_a_start_that_stops_half_way_doesnt_say_ready(self):
        start()
        self.assertTrue(self.row())
        with mock.patch.object(main.milestones, "migrate", side_effect=RuntimeError("stopped")), self.assertRaises(RuntimeError):
            start()
        self.assertIsNone(self.row())
        start()
        self.assertEqual(self.row()["owed"], [])

    def test_a_state_that_cant_be_read_stops_no_start(self):
        start()
        # weakened: the failure can't be had from a real database at will; note() itself runs as it is
        with mock.patch.object(ready, "look", side_effect=ValueError("Quillfeather")):   # weakened: only makes it fail; what note() then does and prints is what is checked
            said = start()
        self.assertIsNone(self.row())
        self.assertNotIn("Quillfeather", said)

    def test_only_a_row_of_the_rule_says_ready(self):
        """0.5.0's rule, as this version reads it: the schema, the version that wrote it, nothing owed."""
        start()
        db = self.open()
        good = self.row()
        for change, want in (({}, YES), ({"by": "0.10.0"}, YES), ({"left": {"record keys": 3}}, YES), ({"by": "0.4.1"}, UNKNOWN),
                             ({"by": None}, UNKNOWN), ({"schema": 77}, UNKNOWN), ({"owed": None}, UNKNOWN),
                             ({"owed": ["milestones"]}, "Ready for 0.5.0: no: milestones")):
            with self.subTest(change):
                dbm.meta_set(db, "ready_for_0.5.0", json.dumps({**good, **change}))
                self.assertEqual(ready.words(ready.read(db)), want)
        for text in ("", "yes", "[]"):
            dbm.meta_set(db, "ready_for_0.5.0", text)
            self.assertEqual(ready.words(ready.read(db)), UNKNOWN)

    def test_row_holds_no_health_data(self):
        planted = ("Quillfeather", "Zanthorium", "88.125")
        self.old(77)
        db = self.open()
        start()
        db.execute("UPDATE profiles SET name='Quillfeather'")
        db.execute("UPDATE events SET body=?, key_hash=NULL", (damaged(json.dumps({"title": "Zanthorium", "v": "88.125"})),))
        for name in ("data.json", "settings.json"):
            with open(os.path.join(prof.profile_dir(1), name), "w") as f:
                f.write('{"Zanthorium": 88.125, Quillfeather')
        said = start()
        self.assertEqual(self.row()["left"], {"record keys": 1, "records files": 1, "settings files": 1})
        for word in planted:
            self.assertNotIn(word, json.dumps(self.row()))
            self.assertNotIn(word, said)

    def test_version_opens_nothing_it_would_make(self):
        path = os.path.join(config.DATA_DIR, "sanguity.db")
        self.assertEqual(command("version").splitlines()[1], UNKNOWN)
        self.assertEqual(os.listdir(config.DATA_DIR), [])
        with open(path, "w") as f:
            f.write("not a database, but long enough to be read as one" * 20)
        self.assertEqual(command("version").splitlines()[1], UNKNOWN)
        os.remove(path)
        start()
        before = sorted(os.listdir(config.DATA_DIR)), os.stat(path).st_mtime_ns
        self.assertEqual(command("version").splitlines()[1], YES)
        self.assertEqual((sorted(os.listdir(config.DATA_DIR)), os.stat(path).st_mtime_ns), before)

    def test_version_first_line_unchanged(self):
        from server import general
        out, beside = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(beside):
            manage.run(["version"])
        self.assertEqual((out.getvalue(), beside.getvalue()), (general.version()["label"] + "\n", UNKNOWN + "\n"))

    def test_about_says_it_with_the_counts(self):
        with contextlib.redirect_stdout(io.StringIO()), TestClient(main.app) as c:
            db = self.open()
            about = "/api/settings/install/about"

            def sign_in(who, **kw):
                accounts.create(db, who, password=PW, **kw)
                c.cookies.clear()
                self.assertEqual(c.post("/api/login", json={"username": who, "password": PW}, headers=H).status_code, 200)
            self.assertEqual(c.get(about).status_code, 401)
            sign_in("ada", is_admin=True)
            self.assertEqual(c.get(about).json()["ready"], YES)
            dbm.meta_set(db, "ready_for_0.5.0", json.dumps({**self.row(), "left": {"record keys": 2, "encryption": 1}}))
            self.assertEqual(c.get(about).json()["ready"], YES + ". Left as they were: encryption (1), record keys (2)")
            sign_in("robin")
            self.assertEqual(c.get(about).status_code, 403)

    def test_about_hidden_in_the_demo(self):
        self.assertEqual(route_policy.DEMO[("GET", "/api/settings/install/about")], route_policy.HIDDEN)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
