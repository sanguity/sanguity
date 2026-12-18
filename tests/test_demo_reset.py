#!/usr/bin/env python3
"""Demo mode's nightly reset (#1176, demo mode 4): the demo profile made again for a new day in one transaction, the
profile, its document ids and its members kept, nothing left over (rows, photo files, import folders, watch layers);
profiles.clear_profile empties every table a profile's deletion takes; a reset that fails part-way leaves the previous
demo whole; it runs only in demo mode. Fictional data only.

  pip install -r requirements-dev.txt
  python3 tests/test_demo_reset.py
"""
import atexit, hashlib, json, os, shutil, subprocess, sys, tempfile, threading, unittest
from datetime import date, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-reset-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "public", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "auth", "data_key"),
                  SANGUITY_SERVE_STATIC="1")
sys.path.insert(0, ROOT)

from unittest import mock   # noqa: E402

from server import atrest, clock, config, db as dbm, demo, demo_reset, doccat, export, insurance, journal_photos, profiles as prof, records, settings, watch_store   # noqa: E402

DB = PID = OWNER = VISITOR = None


def demo_on():
    # weakened: config.DEMO is the switch under test, read at call time so tests set it
    return mock.patch.object(config, "DEMO", True)


def table_hashes(db):
    return {t: hashlib.sha256(repr(sorted(map(tuple, db.execute(f'SELECT * FROM "{t}"')))).encode()).hexdigest()
            for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def counts(db, pid):
    return {t: db.execute(f'SELECT count(*) FROM "{t}" WHERE profile_id=?', (pid,)).fetchone()[0]
            for t in prof.profile_tables(db)}


def profile_files(pid):
    """{each file's path under the profile's folder: its sha256}"""
    base, out = prof.profile_dir(pid), {}
    for root, _, files in os.walk(base):
        for n in files:
            p = os.path.join(root, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, base)] = hashlib.sha256(f.read()).hexdigest()
    return out


def scratch_profile(name):
    """A profile of its own holding the demo, its own parts too (not the demo profile)."""
    pid = prof.create_profile(DB, name, owner_id=OWNER)
    out = os.path.join(TMP, name)
    demo._generate(out)   # sealed, as the demo's folder is
    prof.import_dataset(DB, pid, out, then=lambda db, data, folder: demo.own_parts(db, pid, data, folder=folder))
    return pid


def setUpModule():   # the demo made by demo mode's start path; OWNER the built-in demo-owner
    global DB, PID, OWNER, VISITOR
    dbm.init()
    DB = dbm.connect()
    atrest.check_key(DB); atrest.load_pepper(DB)
    settings.keep_record_names(DB)   # once, as the app's start does: a manage command then finds it done (Command)
    doccat.move_keydocs(DB)   # (#1401) once too, as the app's start does (Command)
    with demo_on():
        VISITOR = demo.start(DB)
    PID, OWNER = demo.profile_id(DB), int(dbm.meta_get(DB, demo.OWNER_META))


class Scratch(unittest.TestCase):
    """Each test's own profiles go after it, so the install holds only the demo again, as a reset requires."""
    def tearDown(self):
        for (pid,) in DB.execute("SELECT id FROM profiles WHERE id != ?", (PID,)).fetchall():
            prof.delete_profile(DB, pid)


class ClearProfile(Scratch):
    def test_every_profile_table_goes_with_its_profile(self):   # the delete's cascade is clear_profile's list
        tables = prof.profile_tables(DB)
        self.assertEqual(len(tables), 49)   # needs-a-look 4 (#1648): unit_choices (owner OK 2026-12-18); refill 3 (#1667): med_supply (owner OK 2026-12-18); visit-prep 5 (#1668): summary_drafts dropped (owner OK 2026-12-17); dev fc27222c; documents 3 (#1401): doc_catalog, doc_tags, doc_links (owner OK 2026-12-14); visit-prep 2 (#1668): visit_preps, visit_prep_items (owner OK 2026-12-17); a new table with profile_id → profiles is cleared by construction; whats-new 1 (#1670): news_seen (owner OK 2026-12-18); needs-a-look 2 (#1671): look_marks, csv_maps (owner OK 2026-12-18); documents 4 (#1402): doc_rules (owner OK 2026-12-18); claim appeals 1 (#1673): claim_appeals (owner OK 2026-12-18)
        for t in tables:
            fk = [f for f in DB.execute(f'PRAGMA foreign_key_list("{t}")') if f["table"] == "profiles"]
            self.assertEqual([f["on_delete"] for f in fk], ["CASCADE"], t)

    def test_links_between_profile_tables_have_an_action(self):   # so the order clear_profile deletes in never matters
        for t in prof.profile_tables(DB):
            for f in DB.execute(f'PRAGMA foreign_key_list("{t}")'):
                if f["table"] not in ("profiles", "users"):
                    self.assertIn(f["on_delete"], ("CASCADE", "SET NULL"), (t, f["from"]))

    def test_import_tables(self):
        self.assertEqual(prof.import_tables(DB), {"documents", "events", "results", "series"})

    def test_clear_profile_leaves_only_what_it_keeps(self):
        pid = scratch_profile("clear1")
        self.assertTrue(os.listdir(journal_photos.folder(pid)) and os.listdir(insurance.folder(pid)))
        with dbm.transaction(DB):
            gone = prof.clear_profile(DB, pid)
        self.assertGreater(gone["journal"], 0)
        self.assertEqual({t: n for t, n in counts(DB, pid).items() if n}, {"memberships": 1})
        self.assertIsNotNone(DB.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone())
        self.assertEqual((os.listdir(journal_photos.folder(pid)), os.listdir(insurance.folder(pid))), ([], []))

    def test_kept_tables_keep_their_rows(self):
        pid = scratch_profile("clear2"); before = counts(DB, pid)
        keep = {"memberships", "imports"} | prof.import_tables(DB)
        with dbm.transaction(DB):
            prof.clear_profile(DB, pid, keep=keep)
        after = counts(DB, pid)
        self.assertEqual({t: after[t] for t in keep}, {t: before[t] for t in keep})
        self.assertEqual(after["journal"], 0)

    def test_a_table_added_later_is_cleared(self):
        DB.execute('CREATE TABLE test_only_notes(id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE)')
        try:
            pid = prof.create_profile(DB, "clear3", owner_id=OWNER)
            DB.execute("INSERT INTO test_only_notes(profile_id) VALUES(?)", (pid,))
            with dbm.transaction(DB):
                prof.clear_profile(DB, pid)
            self.assertEqual(DB.execute("SELECT count(*) FROM test_only_notes").fetchone()[0], 0)
        finally:
            DB.execute("DROP TABLE test_only_notes")

    def test_a_rolled_back_clear_keeps_rows_and_files(self):
        pid = scratch_profile("clear4"); before, files = counts(DB, pid), profile_files(pid)
        with self.assertRaises(ValueError), dbm.transaction(DB):
            prof.clear_profile(DB, pid); raise ValueError("after the clear")
        self.assertEqual((counts(DB, pid), profile_files(pid)), (before, files))

    def test_clear_outside_a_transaction_refuses(self):
        with self.assertRaises(RuntimeError):
            prof.clear_profile(DB, prof.create_profile(DB, "clear5", owner_id=OWNER))


class Pieces(Scratch):
    def test_generate_ends_on_the_day_given(self):
        out = os.path.join(TMP, "gen"); demo._generate(out, date(2026, 11, 15))
        self.assertEqual(prof.read_json(os.path.join(out, "data.json"))["built"], "2026-11-15T06:00:00")

    def test_before_runs_first_in_the_import_transaction(self):
        pid, seen = prof.create_profile(DB, "before1", owner_id=OWNER), []
        out = os.path.join(TMP, "before1"); demo._generate(out)
        prof.import_dataset(DB, pid, out, before=lambda db: seen.append((db.in_transaction, len(records.imports(db, pid)))))
        self.assertEqual(seen, [(True, 0)])

    def test_a_failing_before_saves_nothing(self):
        pid = prof.create_profile(DB, "before2", owner_id=OWNER)
        out = os.path.join(TMP, "before2"); demo._generate(out)
        with self.assertRaises(ValueError):
            prof.import_dataset(DB, pid, out, before=lambda db: (_ for _ in ()).throw(ValueError("no")))
        self.assertEqual(records.imports(DB, pid), [])

    def test_own_parts_adds_its_photos_to_the_callers_list(self):   # so a caller's rollback takes them back
        pid = prof.create_profile(DB, "written1", owner_id=OWNER)
        out = os.path.join(TMP, "written1"); demo._generate(out); data = prof.read_json(os.path.join(out, "data.json"))
        with self.assertRaises(ValueError), export.photo_files(pid) as written, dbm.transaction(DB):
            demo.own_parts(DB, pid, data, folder=out, written=written)
            self.assertEqual(len(written), 4)   # 2 journal photos, 2 card sides ("insurance/…")
            raise ValueError("after own_parts")
        self.assertEqual([n for _, _, fs in os.walk(prof.profile_dir(pid)) for n in fs], [])

    def test_drop_gone_takes_only_layers_of_gone_imports(self):
        pid = scratch_profile("layers1"); d = watch_store.imports_dir(pid); os.makedirs(d, exist_ok=True)
        live = set(os.listdir(d))
        for n in ("999999.json", watch_store.UNDOING + "5-ab"):
            open(os.path.join(d, n), "w").close()
        self.assertTrue(watch_store.drop_gone(DB, pid))
        self.assertEqual(set(os.listdir(d)), live | {watch_store.UNDOING + "5-ab"})
        self.assertFalse(watch_store.drop_gone(DB, pid))


class Reset(Scratch):
    def reset(self, day):
        with demo_on():
            return demo.reset(DB, date.fromisoformat(day))

    def test_reset_moves_the_demo_to_its_new_day(self):
        self.reset("2026-11-14")
        docs = [r[0] for r in DB.execute("SELECT id FROM documents WHERE profile_id=? ORDER BY id", (PID,))]   # (documents 3, #1401, owner OK 2026-12-14) the demo's 8, and the 9th its appeal letter (claim appeals 1b, #1673, owner OK 2026-12-18), each kept
        self.assertEqual(len(docs), 9)   # claim appeals 1b (#1673): the appeal letter (owner OK 2026-12-18)
        self.assertEqual(self.reset("2026-11-15"), {"id": PID, "end": "2026-11-15"})
        self.assertEqual(demo.profile_id(DB), PID)
        self.assertEqual(json.loads(records.served(DB, PID))["built"], "2026-11-15T06:00:00")
        self.assertEqual(dbm.meta_get(DB, demo.BUILT_META), "2026-11-15")
        self.assertEqual([r[0] for r in DB.execute("SELECT id FROM documents WHERE profile_id=? ORDER BY id", (PID,))], docs)
        iid = records.imports(DB, PID)
        self.assertEqual(len(iid), 1)
        self.assertEqual(os.listdir(prof.imported_dir(PID)), [str(iid[0])])
        self.assertEqual(os.listdir(watch_store.imports_dir(PID)), [f"{iid[0]}.json"])
        role = [tuple(r) for r in DB.execute("SELECT user_id, role FROM memberships WHERE profile_id=? ORDER BY role", (PID,))]
        self.assertEqual(role, [(OWNER, "owner"), (VISITOR, "viewer")])
        self.assertTrue({"person.birthDate", "emergency.card", "keyDocs"} <= set(settings.stored(DB, "profile", PID)))

    def test_reset_twice_adds_nothing(self):   # the same day twice: every table and folder the same size
        self.reset("2026-11-15"); before = counts(DB, PID)
        self.reset("2026-11-15")
        self.assertEqual(counts(DB, PID), before)
        self.assertEqual((len(os.listdir(journal_photos.folder(PID))), len(os.listdir(insurance.folder(PID)))), (2, 2))

    def test_a_failed_reset_changes_nothing(self):   # after own_parts wrote its photos, before the commit
        self.reset("2026-11-14"); hashes, files = table_hashes(DB), profile_files(PID)
        # weakened: no real input fails the step after own_parts on demand; left_behind is the transaction's last step
        with mock.patch.object(demo.prof, "left_behind", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.reset("2026-11-15")
        self.assertEqual(table_hashes(DB), hashes)
        self.assertEqual(set(profile_files(PID)), set(files))   # no .img, no .new-, no layer of the failed import
        self.assertEqual(dbm.meta_get(DB, demo.BUILT_META), "2026-11-14")

    def test_a_failed_generation_keeps_yesterdays(self):
        self.reset("2026-11-14"); hashes = table_hashes(DB)
        # weakened: the generator is made to fail; its own failure modes (exit code, timeout) all raise DemoError
        with mock.patch.object(demo, "_generate", side_effect=demo.DemoError("The demo couldn't be made: boom")), \
                self.assertRaises(demo.DemoError):
            self.reset("2026-11-15")
        self.assertEqual(table_hashes(DB), hashes)
        self.assertFalse([n for n in os.listdir(prof.imported_dir(PID)) if n.startswith(prof.UNPACKING)])

    def test_reset_runs_only_in_demo(self):
        hashes = table_hashes(DB)
        # weakened: config.DEMO is the switch under test, read at call time so tests set it
        with mock.patch.object(config, "DEMO", False), self.assertRaises(RuntimeError) as refused:
            demo.reset(DB, date(2026, 11, 15))
        self.assertEqual(str(refused.exception), demo.RESET_NOT_DEMO_SAID)
        self.assertEqual(table_hashes(DB), hashes)

    def test_reset_refuses_a_normal_install_in_demo_mode(self):   # SANGUITY_DEMO=1 set on a person's install by mistake
        prof.create_profile(DB, "Robin (fictional)", owner_id=OWNER)   # a profile besides the demo: not a demo install
        hashes, files = table_hashes(DB), profile_files(PID)
        with demo_on(), self.assertRaises(demo.DemoError) as refused:
            demo.reset(DB, date(2026, 11, 15))
        self.assertEqual(str(refused.exception), demo.NOT_DEMO_INSTALL_SAID)
        self.assertEqual((table_hashes(DB), profile_files(PID)), (hashes, files))

    def test_a_profile_added_while_the_demo_is_made_stops_the_reset(self):   # the check again, in the transaction
        self.reset("2026-11-14"); real = demo._generate

        def made_then_added(out, end):   # the command line adds a profile during the minutes generation takes
            real(out, end)
            prof.create_profile(DB, "Robin (fictional)", owner_id=OWNER)

        # weakened: the generator is wrapped so a profile appears between the first check and the clear
        with demo_on(), mock.patch.object(demo, "_generate", side_effect=made_then_added):
            with self.assertRaises(demo.DemoError) as refused:
                demo.reset(DB, date(2026, 11, 15))
        self.assertEqual(str(refused.exception), demo.NOT_DEMO_INSTALL_SAID)
        self.assertEqual(dbm.meta_get(DB, demo.BUILT_META), "2026-11-14")
        self.assertTrue(DB.execute("SELECT 1 FROM documents WHERE profile_id=?", (PID,)).fetchone())   # not cleared

    def test_reset_refuses_a_demo_profile_demo_mode_doesnt_own(self):
        was = dbm.meta_get(DB, demo.OWNER_META)
        dbm.meta_set(DB, demo.OWNER_META, str(VISITOR))   # an account that isn't the demo profile's owner
        try:
            hashes = table_hashes(DB)
            with demo_on(), self.assertRaises(demo.DemoError) as refused:
                demo.reset(DB, date(2026, 11, 15))
            self.assertEqual(str(refused.exception), demo.NOT_DEMO_INSTALL_SAID)
            self.assertEqual(table_hashes(DB), hashes)
        finally:
            dbm.meta_set(DB, demo.OWNER_META, was)

    def test_no_demo_profile_to_reset(self):
        # weakened: a demo install whose demo profile is gone; making one for real would break the shared demo
        with demo_on(), mock.patch.object(demo, "profile_id", return_value=None), self.assertRaises(demo.DemoError) as e:
            demo.reset(DB)
        self.assertEqual(str(e.exception), demo.NO_DEMO_SAID)


class Nightly(unittest.TestCase):
    def setUp(self):
        demo_reset._failed_on = None

    def test_due(self):
        at = lambda hm: datetime(2026, 11, 15, *hm)
        for now, built, failed, want in (
                (at((0, 4)), "2026-11-14", None, False), (at((0, 5)), "2026-11-14", None, True),
                (at((12, 0)), "2026-11-15", None, False), (at((12, 0)), None, None, True),   # an install from before this slice
                (at((12, 0)), "2026-11-16", None, True),   # the clock moved back
                (at((12, 0)), "2026-11-14", date(2026, 11, 15), False), (at((12, 0)), "2026-11-14", date(2026, 11, 14), True)):
            self.assertIs(demo_reset.due(now, built, failed), want, (now, built, failed))

    def test_tick_resets_once_a_day(self):
        with demo_on():
            self.assertEqual(demo_reset.tick(DB, datetime(2026, 11, 16, 0, 5)), "reset")
            self.assertIsNone(demo_reset.tick(DB, datetime(2026, 11, 16, 9, 0)))
        self.assertEqual(dbm.meta_get(DB, demo.BUILT_META), "2026-11-16")

    def test_a_failed_tick_waits_for_the_next_day(self):
        boom = demo.DemoError("The demo couldn't be made: FileNotFoundError: /data/profiles/1/imported/.new-ab/boom")
        # weakened: the generator is made to fail; its own failure modes all raise DemoError
        with demo_on(), mock.patch.object(demo, "_generate", side_effect=boom) as gen, self.assertLogs("sanguity.demo", "ERROR") as said:
            self.assertEqual(demo_reset.tick(DB, datetime(2026, 11, 17, 0, 5)), "failed")
            self.assertIsNone(demo_reset.tick(DB, datetime(2026, 11, 17, 0, 10)))
            self.assertEqual(gen.call_count, 1)
            self.assertEqual(demo_reset.tick(DB, datetime(2026, 11, 18, 0, 5)), "failed")
        self.assertIn("The demo couldn't be made", said.output[0])
        self.assertNotIn("boom", "\n".join(said.output))   # (#1065) what follows the first ":" may be a path
        self.assertNotIn("/data", "\n".join(said.output))
        self.assertNotRegex("\n".join(said.output), r"\d+\.\d+\.\d+\.\d+")   # no address in a demo log line

    def test_a_tidy_that_fails_after_the_commit_isnt_a_failed_reset(self):
        # weakened: no real input fails dropping the old watch summaries on demand; the reset itself has committed then
        with demo_on(), mock.patch.object(demo, "_tidy_watch", side_effect=OSError("disk full")), \
                self.assertLogs("sanguity", "ERROR") as said:
            self.assertEqual(demo_reset.tick(DB, datetime(2026, 11, 19, 0, 5)), "reset")
        self.assertIsNone(demo_reset._failed_on)
        self.assertEqual(dbm.meta_get(DB, demo.BUILT_META), "2026-11-19")
        self.assertIn("tidying", "\n".join(said.output))
        self.assertNotIn("the nightly reset failed", "\n".join(said.output))

    def test_tick_outside_demo_does_nothing(self):
        hashes = table_hashes(DB)
        # weakened: config.DEMO is the switch under test, read at call time so tests set it
        with mock.patch.object(config, "DEMO", False):
            self.assertIsNone(demo_reset.tick(DB, datetime(2026, 11, 20, 12, 0)))
        self.assertEqual(table_hashes(DB), hashes)

    def test_the_thread_starts_and_stops(self):
        # weakened: the loop is under test, not what a tick does (tick's own tests above)
        with mock.patch.object(demo_reset, "tick", return_value=None) as tick:
            demo_reset.start()
            self.assertIn("sanguity-demo-reset", [t.name for t in threading.enumerate()])
            demo_reset.stop()
        self.assertNotIn("sanguity-demo-reset", [t.name for t in threading.enumerate()])
        self.assertGreaterEqual(tick.call_count, 1)   # its first check runs at once


def manage(*args, demo_mode):
    env = {**os.environ, "SANGUITY_DEMO": "1" if demo_mode else ""}
    return subprocess.run([sys.executable, "-m", "server.manage", *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=400)


class Command(unittest.TestCase):
    def test_the_command_resets_in_demo(self):
        r = manage("demo", "reset", demo_mode=True)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        today = clock.today().isoformat()
        self.assertIn(demo.RESET_DONE_SAID.format(end=today), r.stdout)
        self.assertEqual(dbm.meta_get(DB, demo.BUILT_META), today)

    def test_outside_demo_the_command_refuses(self):
        hashes = table_hashes(DB)
        r = manage("demo", "reset", demo_mode=False)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.strip(), demo.RESET_ONLY_SAID)   # the command's own refusal, not reset's (a traceback)
        self.assertEqual(table_hashes(DB), hashes)


if __name__ == "__main__":
    unittest.main()
