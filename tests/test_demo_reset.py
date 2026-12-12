#!/usr/bin/env python3
"""Demo mode's nightly reset (#1176, demo mode 4): the demo profile made again for a new day in one transaction, the
profile, its document ids and its members kept, nothing left over (rows, photo files, import folders, watch layers);
profiles.clear_profile empties every table a profile's deletion takes; a reset that fails part-way leaves the previous
demo whole; it runs only in demo mode. Fictional data only.

  pip install -r requirements-dev.txt
  python3 tests/test_demo_reset.py
"""
import atexit, hashlib, os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-reset-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "public", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "auth", "data_key"),
                  SANGUITY_SERVE_STATIC="1")
sys.path.insert(0, ROOT)

from unittest import mock   # noqa: E402

from server import atrest, config, db as dbm, demo, insurance, journal_photos, profiles as prof   # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
