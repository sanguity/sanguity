#!/usr/bin/env python3
"""Adding documents on the Documents page (documents 2, #1400): schema step DOC-1's documents.sha, a keyed hash of
each document's stored bytes (server/doc_sha.py), so the same file added again is found; keyed by the pepper, so it
says nothing of the file to someone holding only the database, and stays the same across a rotation of the data key.
Fictional data only.

  python3 tests/test_documents_add.py
"""
import base64, contextlib, hashlib, io, json, os, sys, tempfile, time, unittest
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

import pypdf   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

from server import atrest, config, crypto, db as dbm, doc_sha, journal_photos, main, ocr, pdfdoc, profiles as prof  # noqa: E402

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


FIXTURES = os.path.join(ROOT, "tests", "fixtures", "ocr")
with open(os.path.join(FIXTURES, "scan.jpg"), "rb") as _f:
    SCAN = _f.read()
with open(os.path.join(FIXTURES, "scan.png"), "rb") as _f:
    PNG = _f.read()


def turned(jpeg, v):
    """The JPEG with an EXIF block holding only orientation v, right after its start, as a phone writes it."""
    return jpeg[:2] + journal_photos._orientation_exif(v) + jpeg[2:]


def cmyk_jpeg():
    """SCAN with its frame header saying four components (a CMYK JPEG)."""
    i = 2
    while not (0xC0 <= SCAN[i + 1] <= 0xCF and SCAN[i + 1] not in (0xC4, 0xC8, 0xCC)):
        i += 2 + int.from_bytes(SCAN[i + 2:i + 4], "big")
    return SCAN[:i + 9] + b"\x04" + SCAN[i + 10:]


class Pages(unittest.TestCase):
    """One document of photos (pdfdoc.from_jpegs): each JPEG put in as it is, a page of its own, in order, turned
    upright by its EXIF orientation, which PDF readers ignore."""

    def test_four_photos_make_four_pages(self):
        pdf = pdfdoc.from_jpegs([(SCAN, 0)] * 4)
        r = pypdf.PdfReader(io.BytesIO(pdf))
        self.assertEqual(len(r.pages), 4)
        w, h = ocr.dimensions(SCAN)[0]
        self.assertEqual([float(x) for x in r.pages[0].mediabox[2:]], [w * 72 / 150, h * 72 / 150])
        img = r.pages[0]["/Resources"]["/XObject"]["/Im0"].get_object()
        self.assertEqual((img["/Filter"], img.get_data()[:2]), ("/DCTDecode", b"\xff\xd8"))
        self.assertIn(SCAN, pdf)                                      # put in as it is, never decoded
        self.assertNotIn(b"/Info", pdf); self.assertNotIn(b"/CreationDate", pdf)
        self.assertEqual(pdf, pdfdoc.from_jpegs([(SCAN, 0)] * 4))     # the same pages, the same bytes

    def test_the_text_reader_reads_every_page(self):
        got = [h for h, _ in ocr._pdf_pages(pdfdoc.from_jpegs([(SCAN, 0)] * 4), time.monotonic() + 60)]
        self.assertEqual(got[0], {"count": 4})
        self.assertEqual([h.get("image") for h in got[1:]], ["jpg"] * 4)

    def test_a_turned_photo_makes_an_upright_page(self):
        for v, deg in ((1, 0), (6, 90), (3, 180), (8, 270)):
            photo = journal_photos.strip(turned(SCAN, v))[0]
            self.assertEqual(journal_photos.orientation(photo), v)
            page = pypdf.PdfReader(io.BytesIO(pdfdoc.from_jpegs([(photo, journal_photos.ROTATE.get(v, 0))]))).pages[0]
            self.assertEqual(page.rotation, deg)

    def test_what_cant_be_a_page(self):
        for bad in ([], [(b"\xff\xd8\xff\xe0" + b"\x00" * 40, 0)], [(cmyk_jpeg(), 0)], [(PNG, 0)]):
            with self.assertRaises(ValueError):
                pdfdoc.from_jpegs(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
