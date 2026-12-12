#!/usr/bin/env python3
"""Demo mode's nightly reset (#1176, demo mode 4): the demo profile made again for a new day in one transaction, the
profile, its document ids and its members kept, nothing left over (rows, photo files, import folders, watch layers);
profiles.clear_profile empties every table a profile's deletion takes; a reset that fails part-way leaves the previous
demo whole; it runs only in demo mode. Fictional data only.

  pip install -r requirements-dev.txt
  python3 tests/test_demo_reset.py
"""
import atexit, hashlib, os, shutil, sys, tempfile, unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-reset-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "public", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "auth", "data_key"),
                  SANGUITY_SERVE_STATIC="1")
sys.path.insert(0, ROOT)

from unittest import mock   # noqa: E402

from server import atrest, config, db as dbm, demo, export, insurance, journal_photos, profiles as prof, records, watch_store   # noqa: E402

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
    with demo_on():
        VISITOR = demo.start(DB)
    PID, OWNER = demo.profile_id(DB), int(dbm.meta_get(DB, demo.OWNER_META))


class ClearProfile(unittest.TestCase):
    def test_every_profile_table_goes_with_its_profile(self):   # the delete's cascade is clear_profile's list
        tables = prof.profile_tables(DB)
        self.assertEqual(len(tables), 38)   # dev 6e01a6dd; a new table with profile_id → profiles is cleared by construction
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


class Pieces(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
