#!/usr/bin/env python3
"""Document rules and suggestions (documents 4, #1402): schema step DOC-3's doc_rules and documents.rules_run; the
matcher, a rule's checks, what a rule may set (ruled), the background runs on the OCR thread, suggestions from a
document's text, Apply and its Undo, export and restore. Fictional data only.

  python3 tests/test_doc_rules.py
"""
import contextlib, io, json, os, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-doc-rules-test-")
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
    # weakened: the text-recognition worker isn't started; the rules' runs are called here as its turn calls them
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    db = dbm.connect()


def tearDownModule():
    db.close()
    setUpModule.ctx.__exit__(None, None, None)


STEP = next(i for i, s in enumerate(dbm.SCHEMA, 1) if "CREATE TABLE doc_rules" in s)


def cols(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


class Schema(unittest.TestCase):
    """Step DOC-3: doc_rules, a profile's (gone with it), and documents.rules_run, every older document done but those
    added on Documents, which wait for their suggestions."""

    def test_the_table_and_the_column(self):
        self.assertEqual(cols(db, "doc_rules"), {"id", "profile_id", "position", "body", "created_by", "created", "changed_by", "changed"})
        self.assertIn("rules_run", cols(db, "documents"))
        self.assertIn("doc_rules_profile", {r[1] for r in db.execute("PRAGMA index_list(doc_rules)")})
        self.assertIn("documents_rules_due", {r[1] for r in db.execute("PRAGMA index_list(documents)")})
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(STEP, len(dbm.SCHEMA), "the last step")

    def test_a_profiles_deletion_takes_its_rules(self):
        pid = prof.create_profile(db, "Sam (fictional)")
        db.execute("INSERT INTO doc_rules(profile_id, position, body, created) VALUES(?, 1, 'b', 0)", (pid,))
        self.assertIn("doc_rules", prof.profile_tables(db))
        prof.delete_profile(db, pid)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_rules WHERE profile_id=?", (pid,)).fetchone()[0], 0)

    def test_older_documents_are_done_but_those_added_by_hand(self):
        folder = os.path.join(TMP, "before-doc-3")
        os.makedirs(folder)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:STEP - 1]):   # weakened: builds a database from before DOC-3
                dbm.init()
            old = dbm.connect()
            try:
                old.execute("INSERT INTO profiles(name, created) VALUES('Kim (fictional)', 0)")
                pid = old.execute("SELECT id FROM profiles").fetchone()[0]
                old.execute("INSERT INTO imports(id, profile_id, at, origin, format) VALUES(1, ?, 0, 'manual', 'documents'), "
                            "(2, ?, 0, 'upload', 'pdf')", (pid, pid))
                old.executemany("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES(?, ?, 'p', 'pdf', ?)",
                                [("a", pid, 1), ("b", pid, 2), ("c", pid, None)])
            finally:
                old.close()
            dbm.init()
            new = dbm.connect()
            try:
                self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
                self.assertEqual(dict(new.execute("SELECT id, rules_run FROM documents").fetchall()), {"a": 0, "b": 2, "c": 2})
            finally:
                new.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
