#!/usr/bin/env python3
"""Adding documents on the Documents page (documents 2, #1400): schema step DOC-1's documents.sha, a keyed hash of
each document's stored bytes (server/doc_sha.py), so the same file added again is found; keyed by the pepper, so it
says nothing of the file to someone holding only the database, and stays the same across a rotation of the data key.
Fictional data only.

  python3 tests/test_documents_add.py
"""
import base64, contextlib, hashlib, io, json, os, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-documents-add-test-")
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

from server import atrest, config, crypto, db as dbm, doc_sha, main, ocr, profiles as prof  # noqa: E402

db = None


def setUpModule():
    global db
    # weakened: the text-recognition worker isn't started; these tests hash bytes, never read text
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    db = dbm.connect()


def tearDownModule():
    db.close()
    setUpModule.ctx.__exit__(None, None, None)


class Sha(unittest.TestCase):
    def test_the_column_and_its_index(self):
        cols = {r[1] for r in db.execute("PRAGMA table_info(documents)")}
        self.assertIn("sha", cols)
        self.assertIn("documents_sha", {r[1] for r in db.execute("PRAGMA index_list(documents)")})
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))

    def test_keyed_and_stable(self):
        a = doc_sha.of_bytes(db, b"fictional letter")
        self.assertRegex(a, r"^[0-9a-f]{32}$")
        self.assertEqual(a, doc_sha.of_bytes(db, b"fictional letter"))
        self.assertNotEqual(a, hashlib.sha256(b"fictional letter").hexdigest()[:32])   # keyed: says nothing to the database alone
        self.assertNotEqual(a, doc_sha.of_bytes(db, b"fictional letter."))
        p = os.path.join(TMP, "sealed")
        crypto.write_file(p, b"fictional letter")
        self.assertEqual(doc_sha.of_file(db, p), a)
        self.assertIsNone(doc_sha.of_file(db, os.path.join(TMP, "nothing")))

    def test_a_key_rotation_leaves_it(self):
        a = doc_sha.of_bytes(db, b"fictional scan")
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()
        atrest.seal_everything(db)
        self.assertEqual(doc_sha.of_bytes(db, b"fictional scan"), a)


class Backfill(unittest.TestCase):
    """Documents from before DOC-1 get their hash one a turn of the text-recognition thread (ocr._turn), Tesseract or
    not. The turn is called here as the thread calls it; the thread itself isn't started (setUpModule)."""

    @classmethod
    def setUpClass(cls):
        cls.pid = prof.create_profile(db, "Robin (fictional)")
        folder = os.path.join(TMP, "backfill-set")
        os.makedirs(folder)
        files = {"letter.pdf": b"%PDF-1.4 a fictional letter", "scan.png": b"\x89PNG a fictional scan",
                 "notes.txt": b"fictional notes"}
        for name, data in files.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": i, "t": "2026-10-2%dT09:00:00" % i, "k": "document", "title": "Paper %d" % i}
                                  for i in (1, 2, 3)],
                       "details": {str(i): {"type": "file", "url": name} for i, name in zip((1, 2, 3), files)},
                       "labs": [], "costs": []}, f)
        prof.import_dataset(db, cls.pid, folder)
        cls.files = files

    def setUp(self):
        # step looks across every profile: every row is cleared, so no other profile's row is left NULL or not
        db.execute("UPDATE documents SET sha=NULL")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM documents WHERE profile_id<>?", (self.pid,)).fetchone()[0], 0)

    def rows(self):
        return db.execute("SELECT rowid, path, sha FROM documents WHERE profile_id=? ORDER BY rowid", (self.pid,)).fetchall()

    def test_each_document_gets_its_hash_one_a_turn(self):
        self.assertEqual(len(self.rows()), 3)
        with mock.patch.object(ocr, "available", return_value=False):
            waits = [ocr._turn(db) for _ in range(4)]
        self.assertEqual(waits, [1.0, 1.0, 1.0, ocr.TICK])
        for r in self.rows():
            self.assertRegex(r["sha"], r"^[0-9a-f]{32}$")
            self.assertEqual(r["sha"], doc_sha.of_file(db, crypto.dec(r["path"])))
        want = sorted(doc_sha.of_bytes(db, b) for b in self.files.values())
        self.assertEqual(sorted(r["sha"] for r in self.rows()), want)   # of the bytes as stored

    def test_the_newest_first(self):
        rows = self.rows()
        self.assertTrue(doc_sha.step(db))
        after = self.rows()
        self.assertIsNotNone(after[-1]["sha"])
        self.assertEqual([r["sha"] for r in after[:-1]], [None] * (len(rows) - 1))

    def test_a_missing_file_is_marked_and_left(self):
        newest = self.rows()[-1]
        path = crypto.dec(newest["path"])
        with open(path, "rb") as f:
            kept = f.read()
        os.remove(path)
        try:
            self.assertTrue(doc_sha.step(db))
            self.assertEqual(db.execute("SELECT sha FROM documents WHERE rowid=?", (newest["rowid"],)).fetchone()[0], "")
            self.assertTrue(doc_sha.step(db))   # goes on to another row, never the marked one again
            self.assertTrue(doc_sha.step(db))
            self.assertFalse(doc_sha.step(db))
            self.assertEqual(db.execute("SELECT sha FROM documents WHERE rowid=?", (newest["rowid"],)).fetchone()[0], "")
            self.assertEqual(sum(1 for r in self.rows() if r["sha"] and len(r["sha"]) == 32), 2)
        finally:
            with open(path, "wb") as f:
                f.write(kept)

    def test_a_path_sealed_with_a_key_not_here_is_marked_and_left(self):
        newest = self.rows()[-1]
        foreign = crypto.FIELD + base64.b64encode(crypto._seal(b"/elsewhere/letter.pdf", key=os.urandom(32))).decode()
        db.execute("UPDATE documents SET path=? WHERE rowid=?", (foreign, newest["rowid"]))
        try:
            self.assertTrue(doc_sha.step(db))
            self.assertEqual(db.execute("SELECT sha FROM documents WHERE rowid=?", (newest["rowid"],)).fetchone()[0], "")
            with mock.patch.object(ocr, "available", return_value=False):
                self.assertEqual([ocr._turn(db) for _ in range(3)], [1.0, 1.0, ocr.TICK])   # never picked again
            self.assertEqual(db.execute("SELECT sha FROM documents WHERE rowid=?", (newest["rowid"],)).fetchone()[0], "")
        finally:
            db.execute("UPDATE documents SET path=? WHERE rowid=?", (newest["path"], newest["rowid"]))

    def test_a_hash_failure_never_changes_the_reading_wait(self):
        boom = mock.patch.object(doc_sha, "step", side_effect=crypto.KeyError_("fictional: no such key"))
        quiet = mock.patch.object(ocr.log, "exception")
        with boom, quiet, mock.patch.object(ocr, "available", return_value=True), \
                mock.patch.object(ocr, "step", return_value=True):
            self.assertEqual(ocr._turn(db), 0)   # a document read: the next straight away
        with boom, quiet, mock.patch.object(ocr, "available", return_value=True), \
                mock.patch.object(ocr, "step", return_value=False):
            self.assertEqual(ocr._turn(db), ocr.TICK)
        with boom, quiet, mock.patch.object(ocr, "available", return_value=False):
            self.assertEqual(ocr._turn(db), ocr.TICK)

    def test_a_document_read_waits_nothing(self):
        with mock.patch.object(ocr, "available", return_value=True), mock.patch.object(ocr, "step", return_value=True):
            self.assertEqual(ocr._turn(db), 0)
        self.assertEqual(sum(1 for r in self.rows() if r["sha"] is not None), 1)   # a hash worked out in the same turn

    def test_with_tesseract_and_nothing_to_read_a_hash_still_goes_on(self):
        with mock.patch.object(ocr, "available", return_value=True), mock.patch.object(ocr, "step", return_value=False) as st:
            self.assertEqual(ocr._turn(db), 1.0)
        st.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
