#!/usr/bin/env python3
"""The documents' catalogue (documents 3, #1401): schema step DOC-2's doc_catalog (one row a document, found by a keyed
hash of its record's key, so a re-pull or an undo-and-redo keeps it), doc_tags and doc_links (linked records, a later
slice); the catalogue's tags, the Key documents' move into it, and export and restore. Fictional data only.

  python3 tests/test_doc_catalog.py
"""
import contextlib, io, os, sqlite3, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-doc-catalog-test-")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "no-tesseract"), SANGUITY_TESSDATA=os.path.join(TMP, "tessdata"))
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import config, db as dbm, main, ocr, profiles as prof  # noqa: E402

db = None


def setUpModule():
    global db
    # weakened: the text-recognition worker isn't started; these tests read no document's text
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    db = dbm.connect()


def tearDownModule():
    db.close()
    setUpModule.ctx.__exit__(None, None, None)


class Schema(unittest.TestCase):
    """Step DOC-2: the three tables, each a profile's (gone with it), and the Key documents' move marked to run."""

    @classmethod
    def setUpClass(cls):
        cls.pid = prof.create_profile(db, "Robin (fictional)")

    def test_the_tables(self):
        cols = lambda t: {r[1] for r in db.execute(f"PRAGMA table_info({t})")}
        self.assertEqual(cols("doc_catalog"), {"id", "profile_id", "key_hash", "key", "body", "created_by", "created", "changed_by", "changed"})
        self.assertEqual(cols("doc_tags"), {"id", "profile_id", "name", "colour", "created"})
        self.assertEqual(cols("doc_links"), {"id", "profile_id", "doc_hash", "rec_hash", "body", "state", "created_by", "created"})
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertIn("doc_tags_profile", {r[1] for r in db.execute("PRAGMA index_list(doc_tags)")})
        self.assertIn("doc_links_rec", {r[1] for r in db.execute("PRAGMA index_list(doc_links)")})
        db.execute("BEGIN")
        try:
            with self.assertRaises(sqlite3.IntegrityError):   # one row a document
                for _ in range(2):
                    db.execute("INSERT INTO doc_catalog(profile_id, key_hash, key, body, created) VALUES(?, 'h', 'k', 'b', 0)", (self.pid,))
            with self.assertRaises(sqlite3.IntegrityError):   # linked or unlinked, nothing else
                db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, 'd', 'r', 'b', 'gone', 0)", (self.pid,))
            with self.assertRaises(sqlite3.IntegrityError):   # one link a document and record
                for _ in range(2):
                    db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, 'd', 'r', 'b', 'linked', 0)", (self.pid,))
        finally:
            db.execute("ROLLBACK")

    def test_a_profiles_deletion_takes_them(self):
        pid = prof.create_profile(db, "Sam (fictional)")
        db.execute("INSERT INTO doc_catalog(profile_id, key_hash, key, body, created) VALUES(?, 'h1', 'k', 'b', 0)", (pid,))
        db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, 'n', 3, 0)", (pid,))
        db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, 'd', 'r', 'b', 'linked', 0)", (pid,))
        self.assertIn("doc_catalog", prof.profile_tables(db))
        prof.delete_profile(db, pid)
        for t in ("doc_catalog", "doc_tags", "doc_links"):
            self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0], 0, t)

    def test_the_move_is_marked_to_run(self):
        folder = os.path.join(TMP, "fresh")
        os.makedirs(folder)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            dbm.init()   # the schema steps only: nothing of the app's start-up
            fresh = dbm.connect()
            try:
                self.assertEqual(fresh.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
                self.assertEqual(dbm.meta_get(fresh, "keydocs_moved"), "1")
            finally:
                fresh.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
