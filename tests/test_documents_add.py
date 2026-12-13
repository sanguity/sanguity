#!/usr/bin/env python3
"""Adding documents on the Documents page (documents 2, #1400): schema step DOC-1's documents.sha, a keyed hash of
each document's stored bytes (server/doc_sha.py), so the same file added again is found; keyed by the pepper, so it
says nothing of the file to someone holding only the database, and stays the same across a rotation of the data key.
Fictional data only.

  python3 tests/test_documents_add.py
"""
import contextlib, hashlib, io, os, sys, tempfile, unittest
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

from server import atrest, config, crypto, db as dbm, doc_sha, main, ocr  # noqa: E402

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
