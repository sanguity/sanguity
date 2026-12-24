#!/usr/bin/env python3
"""Adding documents on the Documents page (documents 2, #1400): schema step DOC-1's documents.sha, a keyed hash of
each document's stored bytes (server/doc_sha.py), so the same file added again is found; keyed by the pepper, so it
says nothing of the file to someone holding only the database, and stays the same across a rotation of the data key;
one PDF of photos as pages (pdfdoc.from_jpegs); and each added file's checks (server/doc_add.py): its size before a
byte is read, its type by its bytes, a PDF opened in a process of its own, a picture stripped of its metadata.
Fictional data only.

  python3 tests/test_documents_add.py
"""
import base64, contextlib, hashlib, io, json, os, random, shutil, struct, subprocess, sys, tempfile, time, unittest, zlib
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

from server import accounts, atrest, clock, config, crypto, db as dbm, doc_add, doc_sha, doccat, documents, edits, history, journal_photos, main, notify, ocr, pdfdoc, profiles as prof, records, uploads  # noqa: E402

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
            with mock.patch.object(ocr, "available", return_value=False):   # weakened: no Tesseract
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
        with mock.patch.object(ocr, "available", return_value=True), mock.patch.object(ocr, "step", return_value=False) as st:   # weakened: nothing to read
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


def _sof():
    """Where SCAN's frame header starts (its 0xFF)."""
    i = 2
    while not (0xC0 <= SCAN[i + 1] <= 0xCF and SCAN[i + 1] not in (0xC4, 0xC8, 0xCC)):
        i += 2 + int.from_bytes(SCAN[i + 2:i + 4], "big")
    return i


def cmyk_jpeg():
    """SCAN with its frame header saying four components (a CMYK JPEG)."""
    i = _sof()
    return SCAN[:i + 9] + b"\x04" + SCAN[i + 10:]


def framed(marker=None, bits=None, w=None, h=None):
    """SCAN with its frame header changed: its marker (0xC3 lossless, 0xC9 arithmetic-coded...), its bits, its size."""
    i = _sof()
    m0, b0, h0, w0 = SCAN[i + 1], SCAN[i + 4], *struct.unpack(">HH", SCAN[i + 5:i + 9])
    head = bytes([0xFF, m0 if marker is None else marker]) + SCAN[i + 2:i + 4] + bytes([b0 if bits is None else bits])
    head += struct.pack(">HH", h0 if h is None else h, w0 if w is None else w)
    return SCAN[:i] + head + SCAN[i + 9:]


def encrypted_pdf():
    w = pypdf.PdfWriter()
    w.add_blank_page(200, 200)
    w.encrypt("fictional-pass", algorithm="RC4-128")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


LETTER = pdfdoc.Document(title="A fictional letter")
LETTER.page().text(50, 740, "A fictional letter about a crown", size=12)
LETTER = LETTER.output()
ENCRYPTED_PDF = encrypted_pdf()
HEIC_HEAD = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40
_GPS_TIFF = (b"MM\x00*" + struct.pack(">IH", 8, 1) + struct.pack(">HHII", 0x8825, 4, 1, 26) + b"\0\0\0\0"
             + struct.pack(">H", 1) + struct.pack(">HHII", 0x0001, 2, 2, 0x4E000000) + b"\0\0\0\0" + b"GPS 51.5N fictional")
GPS_JPEG = SCAN[:2] + b"\xff\xe1" + struct.pack(">H", len(_GPS_TIFF) + 8) + b"Exif\x00\x00" + _GPS_TIFF + SCAN[2:]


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

    def test_only_a_baseline_or_progressive_frame(self):
        for m in (0xC0, 0xC1, 0xC2):
            pdfdoc.from_jpegs([(framed(marker=m), 0)])
        for m in (0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):   # lossless, hierarchical, arithmetic-coded
            with self.assertRaises(ValueError, msg=hex(m)):
                pdfdoc.from_jpegs([(framed(marker=m), 0)])

    def test_a_12_bit_jpeg_a_side_of_0_and_a_slanted_page_are_refused(self):
        for bad in ([(framed(bits=12), 0)], [(framed(w=0), 0)], [(framed(h=0), 0)],
                    [(SCAN, 45)], [(SCAN, -90)], [(SCAN, 360)]):
            with self.assertRaises(ValueError):
                pdfdoc.from_jpegs(bad)

    def test_a_page_stays_within_14400_points(self):
        self.assertEqual(pdfdoc.MAX_SIDE, 30000)
        r = pypdf.PdfReader(io.BytesIO(pdfdoc.from_jpegs([(framed(w=30000, h=10), 0)])))
        self.assertEqual(float(r.pages[0].mediabox[2]), 14400)
        for w, h in ((30001, 10), (10, 30001)):
            with self.assertRaises(ValueError) as e:
                pdfdoc.from_jpegs([(framed(w=w, h=h), 0)])
            self.assertIn("30000", str(e.exception))

    def test_orientation_of_garbage_is_1(self):
        photo = turned(SCAN, 6)
        self.assertEqual(journal_photos.orientation(photo), 6)
        for bad in (b"", b"\xff\xd8\xff", photo[:3], photo[:6], photo[:20], b"\xff\xd8\xff" + os.urandom(64),
                    b"\xff\xd8\xff\xe1\x00\x01Exif", b"\xff\xd8\xff\xe1\xff\xffExif\x00\x00MM\x00*\x00\x00\xff\xff",
                    os.urandom(300), PNG):
            self.assertEqual(journal_photos.orientation(bad), 1, bad[:24])
        rnd = random.Random(1400)
        for _ in range(200):
            self.assertIn(journal_photos.orientation(photo[:rnd.randint(0, len(photo))]), (1, 6))


class Checks(unittest.TestCase):
    """doc_add.check: each file of an Add, in order: its size from the manifest (nothing read when it's too big), its
    type from its bytes, a PDF counted in the PDF reader's own process, a picture stripped of its metadata."""

    def test_size_is_checked_before_the_read(self):
        read = mock.Mock(side_effect=AssertionError("read"))
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.check("big.pdf", doc_add.max_bytes() + 1, read, False)
        self.assertEqual((r.exception.status, str(r.exception)), (413, "big.pdf is too big: a document can be at most 200 MB."))
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.check("nothing.pdf", 0, read, False)
        self.assertEqual(str(r.exception), "nothing.pdf is empty: there's nothing in it to read.")
        read.assert_not_called()

    def test_max_bytes_is_the_smaller_cap(self):
        self.assertEqual(doc_add.max_bytes(), min(ocr.MAX_BYTES, config.setting("UPLOAD_MAX_FILE_MB") * config.MB))
        with mock.patch.object(doc_add.uploads, "max_file", return_value=5 * config.MB):
            self.assertEqual(doc_add.max_bytes(), 5 * config.MB)
            with self.assertRaises(doc_add.Refused) as r:
                doc_add.check("big.pdf", 5 * config.MB + 1, mock.Mock(side_effect=AssertionError("read")), False)
            self.assertEqual(str(r.exception), "big.pdf is too big: a document can be at most 5 MB.")
        self.assertEqual(doc_add.MAX_PAGES, 100)

    def test_the_type_is_the_bytes(self):
        ok = lambda name, data, one=False: doc_add.check(name, len(data), lambda: data, one)   # noqa: E731
        self.assertEqual(ok("scan.pdf", SCAN).ext, "jpg")                       # a JPEG named .pdf is a JPEG
        self.assertEqual(ok("letter.jpg", LETTER).ext, "pdf")
        self.assertEqual(ok("scan.jpg", PNG).ext, "png")
        for name, data, said in (
                ("setup.pdf", b"MZ\x90\x00" + os.urandom(200), "setup.pdf isn't a PDF, a JPEG photo or a PNG picture, so it can't be added as a document."),
                ("broken.pdf", b"%PDF-1.7\n" + os.urandom(300), "broken.pdf is damaged or isn't a whole PDF, so it can't be added."),
                ("locked.pdf", ENCRYPTED_PDF, "locked.pdf is protected by a password, so it can't be added: save a copy without the password and add that."),
                ("IMG_0001.heic", HEIC_HEAD, "IMG_0001.heic is a HEIC or AVIF photo: add it with Scan pages, or choose it from the browser's own picker, which sends a JPEG."),
                ("cut.jpg", SCAN[:40], "cut.jpg is damaged or isn't a whole picture, so it can't be added.")):
            with self.assertRaises(doc_add.Refused) as r:
                ok(name, data)
            self.assertEqual((r.exception.status, str(r.exception)), (400, said), name)

    def test_what_is_kept(self):
        got = doc_add.check("letter.pdf", len(LETTER), lambda: LETTER, False)
        self.assertEqual(got, doc_add.Checked("letter.pdf", "pdf", LETTER, 0))   # a PDF stored as sent
        got = doc_add.check("p.png", len(PNG), lambda: PNG, False)
        self.assertEqual((got.ext, got.data, got.rotate), ("png", journal_photos.strip(PNG)[0], 0))
        for v, deg in ((1, 0), (6, 90), (3, 180), (8, 270)):
            got = doc_add.check("turned.jpg", len(turned(SCAN, v)), lambda: turned(SCAN, v), True)
            self.assertEqual((got.ext, got.rotate), ("jpg", deg))

    def test_a_pdf_header_further_in_is_a_pdf(self):
        data = b"\x00" * 500 + LETTER
        self.assertEqual(doc_add.check("l.pdf", len(data), lambda: data, False).ext, "pdf")
        late = b"\x00" * 1100 + LETTER
        with self.assertRaises(doc_add.Refused):
            doc_add.check("l.pdf", len(late), lambda: late, False)

    def test_a_pdf_of_no_pages_and_no_reader(self):
        for got, said, status in ((0, "l.pdf is damaged or isn't a whole PDF, so it can't be added.", 400),
                                  ("unreadable", "l.pdf is damaged or isn't a whole PDF, so it can't be added.", 400),
                                  ("nopypdf", "This server can't check PDFs: its PDF reader is missing.", 503)):
            with mock.patch.object(ocr, "pdf_count", return_value=got), self.assertRaises(doc_add.Refused) as r:   # weakened: each PDF outcome
                doc_add.check("l.pdf", len(LETTER), lambda: LETTER, False)
            self.assertEqual((r.exception.status, str(r.exception)), (status, said))

    def test_pdf_count(self):
        self.assertEqual(ocr.pdf_count(LETTER), 1)
        self.assertEqual(ocr.pdf_count(pdfdoc.from_jpegs([(SCAN, 0)] * 3)), 3)
        self.assertEqual(ocr.pdf_count(ENCRYPTED_PDF), "encrypted")
        self.assertEqual(ocr.pdf_count(b"%PDF-1.7\n" + os.urandom(300)), "unreadable")
        self.assertEqual(ocr.pdf_count(b""), "unreadable")

    def test_pdf_count_stops_the_child_after_the_count(self):
        sent = []
        real = ocr._pdf_pages

        def spy(data, deadline, mode="plain"):
            for h, payload in real(data, deadline, mode):
                sent.append(h)
                yield h, payload
        with mock.patch.object(ocr, "_pdf_pages", spy):   # weakened: a spy
            self.assertEqual(ocr.pdf_count(pdfdoc.from_jpegs([(SCAN, 0)] * 3)), 3)
        self.assertEqual(sent, [{"count": 3}])   # no page rendered

    def test_pdf_count_says_unreadable_when_the_child_says_nothing_in_time(self):
        hung = "import sys, time\nsys.stdin.buffer.read()\ntime.sleep(30)\n"   # a reader that never says a word
        started = time.monotonic()
        with mock.patch.object(ocr, "_PDF_READER", hung):   # weakened: a hung reader
            self.assertEqual(ocr.pdf_count(LETTER, seconds=0.01), "unreadable")
        self.assertLess(time.monotonic() - started, 10)   # stopped at its deadline (at least a second), never waited out
        noisy = "import sys\nsys.stdin.buffer.read()\nprint('not json')\n"
        with mock.patch.object(ocr, "_PDF_READER", noisy):   # weakened: a garbled reader
            self.assertEqual(ocr.pdf_count(LETTER), "unreadable")

    def test_one_document_takes_photos_only(self):
        for name, data, said in (("p.png", PNG, "Pages for one document must be photos (JPEG). Add PNGs as documents of their own."),
                                 ("l.pdf", LETTER, "PDFs can't be joined into one document: add them as documents of their own.")):
            with self.assertRaises(doc_add.Refused) as r:
                doc_add.check(name, len(data), lambda: data, True)
            self.assertEqual(str(r.exception), said)

    def test_a_jpeg_that_cant_be_a_page(self):
        for name, data in (("cmyk.jpg", cmyk_jpeg()), ("deep.jpg", framed(bits=12)), ("lossless.jpg", framed(marker=0xC3)),
                           ("arith.jpg", framed(marker=0xC9))):
            with self.assertRaises(doc_add.Refused) as r:
                doc_add.check(name, len(data), lambda: data, True)
            self.assertEqual(str(r.exception), f"{name} is a kind of JPEG that can't be a page: add it as a document of its own.")
            self.assertEqual(doc_add.check(name, len(data), lambda: data, False).ext, "jpg")   # on its own, as it is
        long = framed(w=30001, h=10)
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.check("long.jpg", len(long), lambda: long, True)
        self.assertEqual(str(r.exception), "long.jpg is too long a picture to be a page: add it as a document of its own.")

    def test_a_side_of_0_is_broken(self):
        for data in (framed(w=0), framed(h=0)):
            for one in (False, True):
                with self.assertRaises(doc_add.Refused) as r:
                    doc_add.check("flat.jpg", len(data), lambda: data, one)
                self.assertEqual(str(r.exception), "flat.jpg is damaged or isn't a whole picture, so it can't be added.")

    def test_too_many_pixels(self):
        big = framed(w=10000, h=6001)
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.check("huge.jpg", len(big), lambda: big, False)
        self.assertEqual(str(r.exception), "huge.jpg is too large a picture (more than 60 million pixels) to add.")

    def test_a_jpeg_pdf_polyglot_is_a_picture_and_stripped(self):
        def seg(m, body):
            return b"\xff" + bytes([m]) + struct.pack(">H", len(body) + 2) + body
        com = seg(0xFE, b"%PDF-1.4 GPS secret fictional")
        exif = seg(0xE1, b"Exif\x00\x00" + _GPS_TIFF)
        poly = SCAN[:2] + com + exif + SCAN[2:] + LETTER
        self.assertIn(b"%PDF-", poly[:1024])
        for one in (False, True):
            try:
                got = doc_add.check("poly.pdf", len(poly), lambda: poly, one)
            except doc_add.Refused as e:
                self.assertEqual(e.status, 400)
                continue
            self.assertEqual(got.ext, "jpg")
            for gone in (b"GPS", b"secret", b"%PDF-", b"Exif", b"\xff\xfe"):
                self.assertNotIn(gone, got.data, gone)
        png_poly = PNG[:33] + struct.pack(">I", 12) + b"tEXt" + b"%PDF-1.4 GPS" + b"\0\0\0\0" + PNG[33:]
        try:
            got = doc_add.check("poly2.pdf", len(png_poly), lambda: png_poly, False)
            self.assertEqual(got.ext, "png"); self.assertNotIn(b"%PDF-", got.data); self.assertNotIn(b"GPS", got.data)
        except doc_add.Refused as e:
            self.assertEqual(e.status, 400)

    def test_a_photo_loses_its_metadata(self):
        self.assertIn(b"GPS", GPS_JPEG)
        got = doc_add.check("gps.jpg", len(GPS_JPEG), lambda: GPS_JPEG, False)
        self.assertNotIn(b"GPS", got.data); self.assertEqual(ocr.dimensions(got.data), ocr.dimensions(GPS_JPEG))

    def test_random_bytes_are_refused_in_words(self):   # property-style: 200 seeded blobs, never an exception but Refused
        rnd = random.Random(1400)
        for i in range(200):
            data = bytes(rnd.getrandbits(8) for _ in range(rnd.randint(1, 4096)))
            data = rnd.choice((b"", b"%PDF-1.4\n", b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) + data
            try:
                doc_add.check(f"blob{i}.pdf", len(data), lambda: data, rnd.random() < .5)
            except doc_add.Refused as e:
                self.assertIn(e.status, (400, 413)); self.assertTrue(str(e).startswith(f"blob{i}.pdf") or str(e).startswith("P"))

    def test_title_of(self):
        for name, want in (("letter-p1.jpg", "letter-p1"), ("Discharge  notes.PDF", "Discharge notes"), (".pdf", "Document"),
                           ("a\u202eb\x07c.pdf", "abc"), ("x" * 300 + ".pdf", "x" * 200), ("no extension", "no extension"),
                           ("Dr. Lee's letter", "Dr. Lee's letter"), (" \t\n.jpg", "Document"), ("tab\there.png", "tab here"),
                           ("zero\u200bwidth.pdf", "zerowidth"), ("", "Document"), ("Visit 12.2024", "Visit 12.2024"),
                           ("Report v1.final", "Report v1.final"), ("scan.JPG", "scan"), ("a.JpEg", "a"), ("b.HEIC", "b"),
                           ("c.heif", "c"), ("d.Png", "d"), ("notes.txt", "notes.txt")):
            self.assertEqual(doc_add.title_of(name), want, name)

    def test_a_family_emoji_stays_one(self):
        family, heart = "\U0001f468\u200d\U0001f469\u200d\U0001f467", "\u2764\ufe0f\u200d\U0001f525"
        self.assertEqual(doc_add.title_of(f"{family} plan {heart}.pdf"), f"{family} plan {heart}")
        self.assertEqual(doc_add.title_of(f"a\u200db\u200d{family}\u200d.pdf"), f"ab{family}", "a joiner anywhere else goes")
        self.assertEqual(doccat.clean({"from": f"The {family}", "note": f"{family}\nx\u200dy"}, set()), {"from": f"The {family}", "note": f"{family}\nxy"})


def letter(words):
    """A one-page fictional letter, its bytes its own."""
    d = pdfdoc.Document(title="A fictional letter")
    d.page().text(50, 740, words, size=12)
    return d.output()


LETTER2, LETTER3, LETTER4 = letter("A fictional letter about a bridge"), letter("Another fictional letter"), letter("A third one")
def tiny_png(shade):
    """A 4 by 4 grey PNG of one shade: a picture whose stored bytes are its own."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    rows = b"".join(b"\0" + bytes([shade]) * 4 for _ in range(4))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


SCAN2 = turned(SCAN, 3)   # a photo of its own bytes (turned upside down)
PW = "fictional-password-1400"


class Adding(unittest.TestCase):
    """doc_add.add: the files of one upload added as documents, each an import and an upload of its own (or one PDF of
    photos), a file already here by its keyed hash refused naming it, and nothing left behind by a refusal."""

    @classmethod
    def setUpClass(cls):
        cls.uid = accounts.create(db, "robin", password=PW)[0]
        cls.who = {"id": cls.uid, "username": "robin"}
        other = prof.create_profile(db, "Alex (fictional)")
        cls.other_upload = cls.send_to(other, ("a.pdf", LETTER))
        cls.made = [other]

    @classmethod
    def tearDownClass(cls):
        # Backfill's doc_sha.step looks across every profile: these profiles' documents go, so it sees only its own
        for pid in cls.made:
            db.execute("DELETE FROM document_text WHERE doc_id IN (SELECT id FROM documents WHERE profile_id=?)", (pid,))
            db.execute("DELETE FROM documents WHERE profile_id=?", (pid,))

    @classmethod
    def send_to(cls, pid, *files):
        """An upload of files, as the upload routes make one: created, each file added, finished."""
        up = uploads.create(db, pid, cls.uid)
        for name, data in files:
            uploads.add_file(db, pid, up, name, io.BytesIO(data))
        uploads.finish(db, pid, up)
        return up

    def send(self, *files):
        return self.send_to(self.pid, *files)

    def add(self, up, files, **kw):
        return doc_add.add(db, self.pid, self.who, up, files, **kw)

    def rows(self):
        n = {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (self.pid,)).fetchone()[0]
             for t in ("imports", "events", "documents")}
        base = os.path.join(TMP, "profiles", str(self.pid), "uploads")
        n["uploads"] = sum(len(fs) for _, _, fs in os.walk(base)) if os.path.isdir(base) else 0
        return n

    def test_a_lone_surrogate_in_a_typed_title_is_refused(self):   # #1561, #1892: 400 (main.unsavable_text), not U+FFFD
        up, before = self.send(("q.jpg", SCAN),), self.rows()
        with self.assertRaises(UnicodeEncodeError):
            self.add(up, ["q.jpg"], one=True, title="Discharge \ud800 papers")
        self.assertEqual(self.rows(), before, "nothing added, the upload kept")

    def test_three_files_are_three_documents(self):
        got = self.add(self.send(("a.pdf", LETTER), ("b.jpg", SCAN), ("c.png", PNG)), ["a.pdf", "b.jpg", "c.png"])
        self.assertEqual([x["title"] for x in got["added"]], ["a", "b", "c"])
        self.assertEqual(len({x["import"] for x in got["added"]}), 3)
        self.assertEqual(got["skipped"], [])
        entry = {e["id"]: e for e in history.entries(db, self.pid)}[got["added"][0]["import"]]
        self.assertEqual((entry["label"], entry["by"]), ("Added on Documents", "robin"))
        self.assertEqual(entry["counts"], {"documents": 1, "typed": {"document": 1}})
        listed = {d["doc"]: d for d in documents.listing(db, self.pid)["docs"]}
        self.assertEqual({listed[x["doc"]]["ext"] for x in got["added"]}, {"pdf", "jpg", "png"})
        # each document's file in an upload of its own, and its sha the stored bytes'
        paths = [crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (x["doc"],)).fetchone()["path"])
                 for x in got["added"]]
        self.assertEqual(len({os.path.dirname(p) for p in paths}), 3)
        for x, p in zip(got["added"], paths):
            sha = db.execute("SELECT sha FROM documents WHERE id=?", (x["doc"],)).fetchone()["sha"]
            self.assertEqual(sha, doc_sha.of_file(db, p))
        imp = db.execute("SELECT origin, format FROM imports WHERE id=?", (got["added"][0]["import"],)).fetchone()
        self.assertEqual((imp["origin"], imp["format"]), ("manual", "documents"))

    def test_the_event_as_added(self):
        got = self.add(self.send(("Clinic note.pdf", LETTER3),), ["Clinic note.pdf"])
        (one,) = got["added"]
        r = db.execute("SELECT body, detail FROM events WHERE id=?", (one["event"],)).fetchone()
        body, detail = json.loads(crypto.dec(r["body"])), json.loads(crypto.dec(r["detail"]))
        sha = db.execute("SELECT sha FROM documents WHERE id=?", (one["doc"],)).fetchone()["sha"]
        self.assertEqual({k: body[k] for k in ("k", "title", "sub", "key")},
                         {"k": "document", "title": "Clinic note", "sub": "Added on Documents", "key": "documents:" + sha})
        self.assertRegex(body["t"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
        self.assertEqual((detail["type"], detail["ext"], detail["src"]), ("file", "pdf", "Added on Documents"))
        self.assertIn("/documents/" + one["doc"], detail["url"])
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (self.last_sent,)).fetchone()["state"], "discarded")

    def setUp(self):
        # a profile of its own for each test: none finds another's documents already here, whatever their order
        self.pid = prof.create_profile(db, "Sam (fictional)")
        self.made.append(self.pid)
        real = self.send_to

        def remember(pid, *files):
            up = real(pid, *files)
            self.last_sent = up
            return up
        self.send_to = remember

    def test_when_it_is_dated(self):
        day = clock.today()
        near = (day - __import__("datetime").timedelta(days=1)).isoformat() + "T23:30:00"
        far = (day - __import__("datetime").timedelta(days=3)).isoformat() + "T08:00:00"
        for at, want in ((near, near), (far, None), ("yesterday", None), (None, None)):
            data = letter(f"A fictional letter dated {at}")
            (one,) = self.add(self.send(("d.pdf", data),), ["d.pdf"], at=at)["added"]
            t = json.loads(crypto.dec(db.execute("SELECT body FROM events WHERE id=?", (one["event"],)).fetchone()[0]))["t"]
            if want:
                self.assertEqual(t, want)
            else:
                self.assertEqual(t[:10], clock.today().isoformat(), at)

    def test_four_photos_as_one_document(self):
        photos = [turned(SCAN, v) for v in (1, 3, 6, 8)]   # four photos of their own bytes: the same one twice is refused
        got = self.add(self.send(*[(f"p{i}.jpg", photos[i]) for i in range(4)]), [f"p{i}.jpg" for i in range(4)],
                       one=True, title="Scanned pages")
        (only,) = got["added"]
        path = crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (only["doc"],)).fetchone()["path"])
        self.assertEqual(len(pypdf.PdfReader(io.BytesIO(crypto.read_file(path))).pages), 4)
        self.assertEqual(only["title"], "Scanned pages")
        tess, control, data = os.path.join(TMP, "bin", "fake-tesseract"), os.path.join(TMP, "fake.json"), os.path.join(TMP, "fake-tessdata")
        os.makedirs(data, exist_ok=True)
        with open(control, "w") as f:
            json.dump({"text": "A fictional scanned letter"}, f)
        with open(os.path.join(data, "eng.traineddata"), "wb") as f:
            f.write(struct.pack("<i", 24) + struct.pack("<24q", *([-1] * 22 + [196, 300])) + b"\0" * 200)
        with open(tess, "w") as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" -I "{os.path.join(ROOT, "tests", "fake_tesseract.py")}" "{control}" "$@"\n')
        os.chmod(tess, 0o755)
        with mock.patch.object(ocr, "TESSERACT", tess), mock.patch.object(ocr, "TESSDATA", data):   # weakened: fake Tesseract
            self.assertEqual(ocr.read(path, "pdf")["pages"], 4)   # text recognition reads it (fake Tesseract, as test_ocr.py)

    def test_a_title_for_one_document_is_cleaned(self):
        got = self.add(self.send(("q.jpg", turned(SCAN, 8)),), ["q.jpg"], one=True, title="  Discharge\tpapers\u202e ")
        self.assertEqual(got["added"][0]["title"], "Discharge papers")
        got = self.add(self.send(("Ward round.jpg", turned(SCAN, 6)),), ["Ward round.jpg"], one=True)
        self.assertEqual(got["added"][0]["title"], "Ward round")

    def test_already_here_names_the_first(self):
        first = self.add(self.send(("letter.pdf", LETTER2),), ["letter.pdf"])["added"][0]
        before = self.rows()
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("copy of letter.pdf", LETTER2),), ["copy of letter.pdf"])
        self.assertEqual(r.exception.status, 409)
        self.assertEqual(str(r.exception), f"copy of letter.pdf is already here: letter, {clock.today().isoformat()}")
        self.assertEqual([k["doc"] for k in r.exception.known], [first["doc"]])
        self.assertEqual(r.exception.known[0], {"file": "copy of letter.pdf", "doc": first["doc"], "title": "letter",
                                                "t": clock.today().isoformat(), "hidden": False})
        self.assertEqual(self.rows(), before | {"uploads": before["uploads"] + 1})   # only the sent one, kept for Skip
        other = self.add(self.send(("letter.pdf", LETTER3),), ["letter.pdf"])   # same name, other bytes
        self.assertEqual(len(other["added"]), 1)

    def test_already_here_only_within_the_profile(self):
        elsewhere = prof.create_profile(db, "Kim (fictional)")
        self.made.append(elsewhere)
        data = letter("A fictional letter in two profiles")
        doc_add.add(db, elsewhere, self.who, self.send_to(elsewhere, ("x.pdf", data)), ["x.pdf"])
        self.assertEqual(len(self.add(self.send(("x.pdf", data),), ["x.pdf"])["added"]), 1)

    def test_skip_the_ones_already_here(self):
        known = letter("A fictional letter to skip")
        first = self.add(self.send(("old.pdf", known),), ["old.pdf"])["added"][0]
        fresh = tiny_png(7)   # a picture of its own pixels (a chunk added to PNG would be stripped, the same as stored)
        up = self.send(("again.pdf", known), ("new.png", fresh))
        with self.assertRaises(doc_add.Refused):
            self.add(up, ["again.pdf", "new.png"])
        got = self.add(up, ["again.pdf", "new.png"], skip_known=True)
        self.assertEqual([x["title"] for x in got["added"]], ["new"])
        self.assertEqual(got["skipped"], [{"file": "again.pdf", "doc": first["doc"], "title": "old", "t": clock.today().isoformat()}])
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()["state"], "discarded")

    def test_every_one_already_here_adds_nothing(self):
        known = letter("A fictional letter added once")
        self.add(self.send(("one.pdf", known),), ["one.pdf"])
        before = self.rows()
        up = self.send(("two.pdf", known),)
        got = self.add(up, ["two.pdf"], skip_known=True)
        self.assertEqual(got["added"], [])
        self.assertEqual(len(got["skipped"]), 1)
        self.assertEqual(self.rows(), before)   # the sent one discarded, the new one too

    def test_the_same_file_twice_in_one_add(self):
        before = self.rows()
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("x.jpg", SCAN2), ("y.jpg", SCAN2)), ["x.jpg", "y.jpg"])
        self.assertEqual(str(r.exception), "y.jpg is the same file as x.jpg.")
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("z.jpg", SCAN2),), ["z.jpg", "z.jpg"])
        self.assertEqual(str(r.exception), "z.jpg is the same file as z.jpg.")
        self.assertEqual(self.rows(), before | {"uploads": before["uploads"] + 3})   # the two sent, nothing else

    def test_already_here_on_a_hidden_record(self):
        data = turned(SCAN, 6)
        (one,) = self.add(self.send(("hide me.jpg", data),), ["hide me.jpg"])["added"]
        with dbm.transaction(db):
            edits.add(db, self.pid, self.uid, "hide", one["event"])
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("again.jpg", data),), ["again.jpg"])
        self.assertEqual((r.exception.status, str(r.exception)),
                         (409, "again.jpg is already here, on a record that's hidden on the Timeline."))
        self.assertTrue(r.exception.known[0]["hidden"])
        self.assertEqual(r.exception.known[0]["doc"], one["doc"])

    def test_a_refusal_leaves_nothing(self):
        before = self.rows()
        for files in ((("ok.pdf", LETTER4), ("bad.pdf", b"%PDF-1.7\nbroken")), (("ok.pdf", LETTER4), ("empty.pdf", b""))):
            up = self.send(*files)
            with self.assertRaises(doc_add.Refused):
                self.add(up, [f for f, _ in files])
            uploads.discard(db, self.pid, up)
        self.assertEqual(self.rows(), before)

    def test_a_failure_in_the_transaction_leaves_nothing(self):
        before = self.rows()
        up = self.send(("ok1.pdf", letter("Fictional one")), ("ok2.pdf", letter("Fictional two")))
        with mock.patch.object(doc_add.records, "store", side_effect=RuntimeError("fictional failure")):
            with self.assertRaises(RuntimeError):
                self.add(up, ["ok1.pdf", "ok2.pdf"])
        uploads.discard(db, self.pid, up)
        self.assertEqual(self.rows(), before)

    def test_a_file_not_in_the_upload(self):
        up = self.send(("here.pdf", LETTER4),)
        with self.assertRaises(doc_add.Refused) as r:
            self.add(up, ["here.pdf", "gone.pdf"])
        self.assertEqual((r.exception.status, str(r.exception)), (400, "That upload doesn't hold gone.pdf."))
        receiving = uploads.create(db, self.pid, self.uid)
        uploads.add_file(db, self.pid, receiving, "late.pdf", io.BytesIO(LETTER4))
        with self.assertRaises(doc_add.Refused) as r:
            self.add(receiving, ["late.pdf"])
        self.assertEqual(str(r.exception), "That upload doesn't hold late.pdf.")

    def test_a_second_add_of_the_same_upload_says_it_was_already_added(self):   # (#1889)
        up = self.send(("twice.pdf", LETTER4),)
        self.add(up, ["twice.pdf"])
        with self.assertRaises(doc_add.Refused) as r:
            self.add(up, ["twice.pdf"])
        self.assertEqual((r.exception.status, str(r.exception)),
                         (409, "These files were already added as documents, or the upload was removed."))

    def test_another_profiles_upload_is_not_found(self):
        with self.assertRaises(uploads.UploadError):
            self.add(self.other_upload, ["a.pdf"])

    def test_too_many_pages(self):
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("p.jpg", SCAN),), ["p.jpg"] * (doc_add.MAX_PAGES + 1), one=True)
        self.assertEqual(str(r.exception), "One document can have at most 100 pages.")

    def test_too_many_files(self):   # Task 4's review: the PDF checks can't hold a request for minutes
        self.assertEqual(doc_add.MAX_FILES, 100)
        names = [f"f{i}.pdf" for i in range(doc_add.MAX_FILES + 1)]
        with mock.patch.object(doc_add, "check", side_effect=AssertionError("checked")):   # weakened: never read
            with self.assertRaises(doc_add.Refused) as r:
                self.add(self.send(("f0.pdf", LETTER4),), names)
        self.assertEqual((r.exception.status, str(r.exception)),
                         (413, "One Add can take at most 100 files: add the rest in another."))
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("n.pdf", LETTER4),), [])
        self.assertEqual(str(r.exception), "Choose at least one file to add.")

    def test_the_pdf_checks_share_one_time_budget(self):   # Task 4's review: at most CHECK_SECONDS for every PDF of an Add
        seen = []

        def slow(data, seconds=60):
            seen.append(seconds)
            return "unreadable"
        up = self.send(("a.pdf", letter("Fictional a")), ("b.pdf", letter("Fictional b")))
        clock_now = [1000.0]
        # weakened: slow count
        with mock.patch.object(ocr, "pdf_count", side_effect=slow), \
                mock.patch.object(doc_add.time, "monotonic", side_effect=lambda: clock_now[0] + doc_add.CHECK_SECONDS * (len(seen) > 0)):
            with self.assertRaises(doc_add.Refused) as r:
                self.add(up, ["a.pdf", "b.pdf"])
        self.assertEqual(str(r.exception), "These files took too long to check, so nothing was added: add fewer at once.")
        self.assertLessEqual(seen[0], doc_add.CHECK_SECONDS)

    def test_a_later_pdf_gets_what_is_left_of_the_budget(self):
        now, seen = [1000.0], []

        def counted(data, seconds=60):
            seen.append(seconds)
            now[0] += 100   # each count takes 100 seconds
            return 1
        up = self.send(*[(f"t{i}.pdf", letter(f"Fictional timed {i}")) for i in range(3)])
        # weakened: slow count
        with mock.patch.object(ocr, "pdf_count", side_effect=counted), \
                mock.patch.object(doc_add, "_monotonic", side_effect=lambda: now[0]):   # weakened: set clock
            with self.assertRaises(doc_add.Refused) as r:
                self.add(up, [f"t{i}.pdf" for i in range(3)])
        self.assertEqual(str(r.exception), "These files took too long to check, so nothing was added: add fewer at once.")
        self.assertEqual(seen, [60, 20])   # the second gets the 20 seconds left; the third is refused before a count

    def test_an_add_with_nothing_already_here_lists_nothing_under_the_lock(self):
        # weakened: records.document_list wrapped to see when it's called; what it answers is the real one's
        under_lock, real = [], records.document_list

        def spy(db_, pid):
            under_lock.append(db_.in_transaction)
            return real(db_, pid)
        self.add(self.send(("first.pdf", letter("Fictional first of two")),), ["first.pdf"])
        with mock.patch.object(records, "document_list", side_effect=spy):   # weakened: a spy
            self.add(self.send(("second.pdf", letter("Fictional second of two")),), ["second.pdf"])
            self.assertNotIn(True, under_lock)
            data = letter("Fictional first of two")
            with self.assertRaises(doc_add.Refused):
                self.add(self.send(("again.pdf", data),), ["again.pdf"])
        self.assertEqual(under_lock[0], False)   # read before the lock, so the one under it finds it kept

    def test_a_failure_after_the_commit_keeps_what_was_added(self):
        up = self.send(("kept.pdf", letter("Fictional kept after commit")),)
        with mock.patch.object(ocr, "wake", side_effect=RuntimeError("fictional failure after commit")):   # weakened: late failure
            with self.assertRaises(RuntimeError):
                self.add(up, ["kept.pdf"])
        (r,) = db.execute("SELECT path FROM documents WHERE profile_id=?", (self.pid,)).fetchall()
        self.assertTrue(os.path.isfile(crypto.dec(r["path"])))   # its upload never discarded
        self.assertEqual(uploads.in_use(db, self.pid, int(os.path.basename(os.path.dirname(crypto.dec(r["path"]))))),
                         "A saved record's document is stored in this upload: remove the record first.")

    def test_one_file_held_at_a_time(self):   # 100 files of 200 MB are never in memory at once
        held, most = [0], [0]
        real = doc_add.check

        def counting(name, size, read, one, deadline=None):
            got = real(name, size, read, one, deadline)
            held[0] += 1
            most[0] = max(most[0], held[0])
            return got
        real_write = uploads.add_file

        def written(*a, **kw):
            held[0] -= 1
            return real_write(*a, **kw)
        up = self.send(*[(f"h{i}.pdf", letter(f"Fictional held {i}")) for i in range(3)])
        with mock.patch.object(doc_add, "check", side_effect=counting), mock.patch.object(doc_add.uploads, "add_file", side_effect=written):   # weakened: counted
            self.assertEqual(len(self.add(up, [f"h{i}.pdf" for i in range(3)])["added"]), 3)
        self.assertEqual(most[0], 1)

    def test_pages_together_at_most_one_documents_size(self):
        up = self.send(*[(f"s{i}.jpg", SCAN) for i in range(3)])
        # weakened: small cap
        with mock.patch.object(doc_add, "max_bytes", return_value=2 * len(SCAN) + 1), \
                mock.patch.object(doc_add, "check", side_effect=AssertionError("read")):   # weakened: never read
            with self.assertRaises(doc_add.Refused) as r:
                self.add(up, [f"s{i}.jpg" for i in range(3)], one=True)
        self.assertEqual((r.exception.status, str(r.exception)),
                         (413, "These pages are too big together: a document can be at most 0 MB."))

    def test_a_long_name_is_cut_short_in_the_words(self):   # Task 4's review
        long = "x" * 300 + ".exe"
        with self.assertRaises(doc_add.Refused) as r:
            doc_add.check(long, 10, lambda: b"MZ" + b"\0" * 8, False)
        self.assertEqual(str(r.exception), "x" * 79 + "… isn't a PDF, a JPEG photo or a PNG picture, so it can't be added as a document.")
        self.assertEqual(doc_add.shown("y" * 80), "y" * 80)
        self.assertEqual(doc_add.shown("y" * 81), "y" * 79 + "…")
        name = "n" * 120 + ".jpg"
        up = self.send((name, SCAN2), ("short.jpg", SCAN2))
        with self.assertRaises(doc_add.Refused) as r:
            self.add(up, ["short.jpg", name])
        self.assertEqual(str(r.exception), "n" * 79 + "… is the same file as short.jpg.")


    def stored_upload(self, doc):
        """(upload id, its file's name) of the upload holding document doc's stored file."""
        path = crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()["path"])
        up = int(os.path.basename(os.path.dirname(path)))
        return up, uploads.manifest(db, self.pid, up), path

    def test_an_upload_a_saved_document_uses_is_refused(self):   # final review: its files would be deleted
        (first,) = self.add(self.send(("kept letter.pdf", letter("A fictional letter kept")),), ["kept letter.pdf"])["added"]
        up, names, path = self.stored_upload(first["doc"])
        before = self.rows()
        for skip in (True, False):
            with self.assertRaises(doc_add.Refused) as r:
                self.add(up, names, skip_known=skip)
            self.assertEqual((r.exception.status, str(r.exception)), (409, doc_add.IN_USE_WORDS))
            self.assertIsNone(r.exception.known)
        self.assertEqual(self.rows(), before)
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()["state"], "ready")
        self.assertTrue(crypto.read_file(path).startswith(b"%PDF-"))   # the first document's file still opens
        listed = {d["doc"]: d for d in documents.listing(db, self.pid)["docs"]}
        self.assertIn(first["doc"], listed)

    def test_an_upload_an_import_read_is_refused(self):
        up = self.send(("imported.pdf", letter("A fictional letter an import read")),)
        for state in ("done", "failed", "running"):
            db.execute("DELETE FROM jobs WHERE upload_id=?", (up,))
            db.execute("INSERT INTO jobs(profile_id, upload_id, created_by, state, created) VALUES(?, ?, ?, ?, ?)",
                       (self.pid, up, self.uid, state, dbm.now()))
            with self.assertRaises(doc_add.Refused) as r:
                self.add(up, ["imported.pdf"], skip_known=True)
            self.assertEqual((r.exception.status, str(r.exception)), (409, doc_add.IN_USE_WORDS), state)
            self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()["state"], "ready")
        db.execute("DELETE FROM jobs WHERE upload_id=?", (up,))

    def test_an_upload_taken_up_meanwhile_is_refused_under_the_lock(self):
        # weakened: records.document_list (read just before the write lock) wrapped to start an import of the upload then
        up = self.send(("raced.pdf", letter("A fictional letter raced")),)
        before = self.rows()
        real = records.document_list

        def meanwhile(db_, pid):
            if not db_.execute("SELECT 1 FROM jobs WHERE upload_id=?", (up,)).fetchone():
                db_.execute("INSERT INTO jobs(profile_id, upload_id, created_by, state, created) VALUES(?, ?, ?, 'queued', ?)",
                            (self.pid, up, self.uid, dbm.now()))
            return real(db_, pid)
        with mock.patch.object(records, "document_list", side_effect=meanwhile):   # weakened: a race
            with self.assertRaises(doc_add.Refused) as r:
                self.add(up, ["raced.pdf"])
        self.assertEqual((r.exception.status, str(r.exception)), (409, doc_add.IN_USE_WORDS))
        self.assertEqual(self.rows(), before)
        self.assertEqual(db.execute("SELECT state FROM uploads WHERE id=?", (up,)).fetchone()["state"], "ready")
        db.execute("DELETE FROM jobs WHERE upload_id=?", (up,))

    def test_the_same_photo_twice_as_pages_of_one_document(self):   # final review: the page renames it "x (2).jpg"
        before = self.rows()
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("p.jpg", SCAN2), ("q.jpg", SCAN), ("p (2).jpg", SCAN2)), ["p.jpg", "q.jpg", "p (2).jpg"],
                     one=True)
        self.assertEqual((r.exception.status, str(r.exception)), (400, "p (2).jpg is the same file as p.jpg."))
        self.assertEqual(self.rows(), before | {"uploads": before["uploads"] + 3})   # the three sent, nothing else

    def test_already_here_names_a_shown_copy_before_a_hidden_one(self):   # final review: the oldest match was hidden
        data = letter("A fictional letter in two places")
        (old,) = self.add(self.send(("old copy.pdf", data),), ["old copy.pdf"])["added"]
        (new,) = self.add(self.send(("new copy.pdf", letter("A fictional stand-in")),), ["new copy.pdf"])["added"]
        sha = db.execute("SELECT sha FROM documents WHERE id=?", (old["doc"],)).fetchone()["sha"]
        db.execute("UPDATE documents SET sha=? WHERE id=?", (sha, new["doc"]))   # the same file, as another import's backfill finds it
        with dbm.transaction(db):
            edits.add(db, self.pid, self.uid, "hide", old["event"])
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("again.pdf", data),), ["again.pdf"])
        self.assertEqual((r.exception.status, str(r.exception)),
                         (409, f"again.pdf is already here: new copy, {clock.today().isoformat()}"))
        self.assertEqual([(k["doc"], k["hidden"]) for k in r.exception.known], [(new["doc"], False)])
        with dbm.transaction(db):
            edits.add(db, self.pid, self.uid, "hide", new["event"])
        with self.assertRaises(doc_add.Refused) as r:
            self.add(self.send(("again.pdf", data),), ["again.pdf"])
        self.assertEqual(str(r.exception), "again.pdf is already here, on a record that's hidden on the Timeline.")
        self.assertEqual([(k["doc"], k["hidden"]) for k in r.exception.known], [(old["doc"], True)])


SEND_JS = r"""
const fs = require("fs"), vm = require("vm");
const [status, body, kept] = JSON.parse(process.argv[2]), calls = [];
const reply = (code, j) => ({ok: code < 400, status: code, json: async () => j});
const ctx = {PROFILE: {id: 1}, console, api: async (url, opts = {}) => {
  calls.push([url, opts.method || "GET"]);
  if (url.endsWith("/documents/add")) return reply(status, body);
  return reply(200, url.endsWith("/uploads") ? {id: 7} : {});
}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
ctx.docAddSend([{name: "a.pdf"}], {upload: kept ? {id: 5, names: ["a.pdf"]} : null}).then(
  () => console.log(JSON.stringify({calls})),
  e => setTimeout(() => console.log(JSON.stringify({calls, status: e.status, upload: e.upload, known: e.known})), 0));
"""


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class DialogKeeps(unittest.TestCase):
    """www/js/doc-add.js docAddSend (final review): the upload sent is kept only for Already here (a 409 naming what it
    matched, for Skip the ones already here); any other refusal, a 409 too, discards it."""

    def send(self, status, body, kept=False):
        out = subprocess.run(["node", "-e", SEND_JS, os.path.join(ROOT, "www", "js", "doc-add.js"), json.dumps([status, body, kept])],
                             capture_output=True, text=True, timeout=60, check=True)
        return json.loads(out.stdout)

    def test_already_here_keeps_the_upload(self):
        known = [{"file": "a.pdf", "doc": "d1", "title": "Letter", "t": "2026-12-13", "hidden": False}]
        got = self.send(409, {"detail": "a.pdf is already here: Letter, 2026-12-13", "known": known})
        self.assertEqual((got["status"], got["upload"], got["known"]), (409, {"id": 7, "names": ["a.pdf"]}, known))
        self.assertNotIn(["profiles/1/uploads/7", "DELETE"], got["calls"])

    def test_another_409_discards_it(self):
        for kept, up in ((False, 7), (True, 5)):
            for body in ({"detail": "This upload isn't finished."}, {"detail": doc_add.IN_USE_WORDS, "known": None}):
                got = self.send(409, body, kept)
                self.assertEqual((got["status"], got["upload"], got["known"]), (409, None, None), body)
                self.assertIn([f"profiles/1/uploads/{up}", "DELETE"], got["calls"], body)

    def test_any_other_refusal_discards_it(self):
        got = self.send(400, {"detail": "That upload doesn't hold a.pdf.", "known": None})
        self.assertEqual((got["status"], got["upload"]), (400, None))
        self.assertIn(["profiles/1/uploads/7", "DELETE"], got["calls"])


# the Add documents dialog in node, over pagejs's NODES: D, the dialog; ASKED, the questions asked (answered YES); CALLS, the requests
ADD_PAGE = """
  var PROFILE = {id: 1}, D = null, YES = false, ASKED = [], CALLS = [], HOLD = null, TOASTS = [], sgLeaving = false, DATA = null, canEdit = () => true, icon = () => node("i", {}, []), addEventListener = () => {},
    removeEventListener = () => {}, PHONE = {matches: true, addEventListener() {}, removeEventListener() {}}, openDialog = d => { d.open = true; }, toast = t => { TOASTS.push(t); }, announce = () => {}, signedOutSaid = () => [],
    ask = async o => { ASKED.push([o.title, o.message]); return YES; }, FILE = {name: "a.pdf"},
    phoneSheet = (t, ...kids) => { D = node("dialog", {}, kids); D.classList.contains = () => false; D.remove = () => {}; D.close = () => { D.open = false; D.fire("close"); }; return D; },
    api = async (p, o) => { CALLS.push([o.method, p.split("/").slice(2).join("/").split("?")[0]]); if (HOLD) await HOLD(p, o); return {ok: true, status: 200, json: async () => ({id: 7, added: [{title: "a", doc: "x"}]})}; };"""


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class DialogCloses(unittest.TestCase):
    """www/js/doc-add.js: Escape (or a sheet swiped down, or its ✕) asks before files chosen or pages scanned are
    dropped; Cancel closes, and an Add on its way then goes no further"""

    def page(self, body):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import NODES, page_js
        return page_js("(async () => { const settle = async () => { for (let i = 0; i < 100; i++) await null; };"
                       " const escape = async (target = D) => { let kept = false; for (const f of D.on.cancel || []) f({target, preventDefault() { kept = true; }}); if (!kept && target === D) D.close(); await settle(); };"
                       + body + "})()", ["doc-add.js"], NODES + ADD_PAGE)

    def test_escape_asks_with_files_chosen(self):
        got = self.page("""docAddOpen([FILE]); await escape(); const kept = [ASKED.length, D.open, docAddUI?.files.length];
          await escape(D.querySelector("#docAddPick")); const picker = ASKED.length;   // (the file picker's own cancel)
          const swiped = D.sgDismiss?.(); await settle(); YES = true; await escape(); return [kept, picker, swiped, ASKED.length, D.open, ASKED[0]];""")
        self.assertEqual(got, [[1, True, 1], 1, False, 3, False, ["Close without adding?", "What you chose or scanned here isn't added yet."]])

    def test_escape_asks_with_pages_scanned_and_not_with_nothing(self):
        got = self.page("""docAddOpen(); docAddUI.scan.pages.push(FILE); await escape(); const pages = [ASKED.length, D.open];
          docAddUI.scan.pages.length = 0; await escape(); return [pages, ASKED.length, D.open];""")
        self.assertEqual(got, [[1, True], 1, False])

    def test_cancel_stops_an_add_on_its_way(self):
        got = self.page("""docAddOpen([FILE, {name: "b.pdf"}]); HOLD = p => { if (p.includes("a.pdf")) D.querySelector("#docAddCancel").fire("click"); };
          D.querySelector("#docAddGo").fire("click"); await settle(); return [CALLS, TOASTS, D.open];""")
        self.assertEqual(got, [[["POST", "uploads"], ["PUT", "uploads/7/files"], ["DELETE", "uploads/7"]], [], False])

    def test_cancel_once_everything_is_sent_stops_it_too(self):
        got = self.page("""docAddOpen([FILE]); HOLD = p => { if (p.endsWith("/finish")) D.querySelector("#docAddCancel").fire("click"); };
          D.querySelector("#docAddGo").fire("click"); await settle(); return [CALLS.slice(2), TOASTS];""")
        self.assertEqual(got, [[["POST", "uploads/7/finish"], ["DELETE", "uploads/7"]], []])

    def test_cancel_as_the_server_adds_them_says_they_were_added(self):
        got = self.page("""docAddOpen([FILE]); docsFoundAgain = () => {}; HOLD = p => { if (p.endsWith("documents/add")) D.querySelector("#docAddCancel").fire("click"); };
          D.querySelector("#docAddGo").fire("click"); await settle(); return [CALLS.filter(c => c[0] === "DELETE"), TOASTS];""")
        self.assertEqual(got, [[], ["Added a."]])

class ReadyIn(unittest.TestCase):
    def test_a_receiving_upload_made_ready_in_the_callers_transaction(self):
        pid = prof.create_profile(db, "Lee (fictional)")
        up = uploads.create(db, pid, None)
        uploads.add_file(db, pid, up, "a.pdf", io.BytesIO(LETTER))
        with self.assertRaises(AssertionError):
            uploads.ready_in(db, pid, up)   # only inside a transaction
        with self.assertRaises(RuntimeError), dbm.transaction(db):
            uploads.ready_in(db, pid, up)
            raise RuntimeError("rolled back")
        self.assertEqual(uploads.ready_entries(db, pid, up), [])
        with dbm.transaction(db):
            uploads.ready_in(db, pid, up)
        (e,) = uploads.ready_entries(db, pid, up)
        self.assertEqual((e["p"], e["n"]), ("a.pdf", len(LETTER)))
        self.assertEqual(crypto.read_file(os.path.join(uploads.folder(pid, up), e["f"])), LETTER)
        self.assertEqual(db.execute("SELECT files, bytes FROM uploads WHERE id=?", (up,)).fetchone()[:], (1, len(LETTER)))
        with self.assertRaises(uploads.UploadError), dbm.transaction(db):
            uploads.ready_in(db, pid, up)   # ready already


class Label(unittest.TestCase):
    def test_added_on_documents(self):
        self.assertEqual(history.BY_FORMAT, {"documents": "Added on Documents"})
        self.assertEqual(history.label("documents", "manual"), "Added on Documents")
        self.assertEqual(history.label("manual", "manual"), "Typed in")
        self.assertEqual((doc_add.FORMAT, doc_add.LABEL), ("documents", "Added on Documents"))



LETTER5, LETTER6, LETTER7 = letter("A fifth fictional letter"), letter("A sixth fictional letter"), letter("A seventh one")
LETTER8 = letter("An eighth fictional letter (whats-new 4)")
H = {"X-Sanguity": "1"}
ROLES = {"robin": None, "eddie": "editor", "vera": "viewer", "stan": None}   # robin owns the profile; stan's isn't shared


class Routes(unittest.TestCase):
    """POST …/documents/add (Task 6): an editor's, refused in words with its status (never a 500), logged as a count, and
    an Add sent twice with the same X-Sanguity-Once key added once."""

    @classmethod
    def setUpClass(cls):
        cls.uid = {}
        for n in ROLES:
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=PW)[0]
        cls.pid = prof.create_profile(db, "Pat (fictional)", owner_id=cls.uid["robin"])
        for n, role in ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        cls.c = {}
        for n in ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c
        cls.url = f"/api/profiles/{cls.pid}/documents/add"

    @classmethod
    def tearDownClass(cls):   # as Adding's: Backfill's doc_sha.step sees only its own documents
        db.execute("DELETE FROM document_text WHERE doc_id IN (SELECT id FROM documents WHERE profile_id=?)", (cls.pid,))
        db.execute("DELETE FROM documents WHERE profile_id=?", (cls.pid,))

    def up(self, who, *files):
        """An upload of files to the profile, sent by who, as the upload routes make one (none: one still receiving)."""
        up = uploads.create(db, self.pid, self.uid[who])
        for name, data in files:
            uploads.add_file(db, self.pid, up, name, io.BytesIO(data))
        if files:
            uploads.finish(db, self.pid, up)
        return up

    def rows(self):
        n = {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (self.pid,)).fetchone()[0]
             for t in ("imports", "events", "documents")}
        base = os.path.join(TMP, "profiles", str(self.pid), "uploads")
        n["uploads"] = sum(len(fs) for _, _, fs in os.walk(base)) if os.path.isdir(base) else 0
        return n

    def logged(self):
        return [(r["action"], json.loads(crypto.dec(r["detail"])) if r["detail"] else None, r["actor"])
                for r in db.execute("SELECT action, detail, actor FROM activity WHERE profile_id=? AND action='documents' "
                                    "ORDER BY id", (self.pid,))]

    def test_a_document_added_tells_the_others(self):   # (#1670, whats-new 4) doc_add._store: new records, not to who added it
        with mock.patch.object(notify, "new_results") as told:   # weakened: asserts notify.imported reaches new_results with eddie excluded; notify itself is tested end-to-end in test_notify.py
            r = self.c["eddie"].post(self.url, json={"upload": self.up("eddie", ("n.pdf", LETTER8)), "files": ["n.pdf"]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        (added,) = r.json()["added"]
        self.assertEqual([(c.args[1:], c.kwargs) for c in told.call_args_list], [((self.pid, added["import"]), {"besides": {self.uid["eddie"]}})])

    def test_roles(self):
        url = f"/api/profiles/{self.pid}/documents/add"
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            r = (self.c[who] if who else TestClient(main.app)).post(url, json={"upload": self.up("vera"), "files": ["a.pdf"]}, headers=H)
            self.assertEqual(r.status_code, want, who)
        r = self.c["eddie"].post(url, json={"upload": self.up("eddie", ("a.pdf", LETTER5)), "files": ["a.pdf"]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        (added,) = r.json()["added"]
        self.assertEqual((added["title"], r.json()["skipped"]), ("a", []))

    def test_a_plain_def_never_on_the_event_loop(self):   # Task 5's review: doc_add.add blocks (the PDF reader's process)
        from server import routes_documents
        import inspect
        self.assertFalse(inspect.iscoroutinefunction(routes_documents.documents_add))

    def test_logged_as_a_count(self):
        before = self.logged()
        r = self.c["robin"].post(self.url, json={"upload": self.up("robin", ("Clinic letter.pdf", LETTER6), ("p.png", tiny_png(77))),
                                                 "files": ["Clinic letter.pdf", "p.png"]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.logged()[len(before):], [("documents", {"change": "add", "count": 2}, "robin")])   # no title, no name

    def test_refusals_say_why_never_500(self):
        for files, status in (((("big.pdf", LETTER6),), 413), ((("x.exe", b"MZ\x90"),), 400),
                              ((("e.pdf", b""), ("ok.pdf", LETTER6)), 400)):
            up = self.up("robin", *files)
            before, logged = self.rows(), self.logged()
            with mock.patch.object(doc_add, "max_bytes", return_value=10) if status == 413 else contextlib.nullcontext():   # weakened: small cap
                r = self.c["robin"].post(self.url, json={"upload": up, "files": [n for n, _ in files]}, headers=H)
            self.assertEqual(r.status_code, status, r.text)
            self.assertIn(files[0][0], r.json()["detail"])
            self.assertIsNone(r.json()["known"])
            self.assertEqual((self.rows(), self.logged()), (before, logged), files[0][0])

    def test_already_here_says_what_it_matched(self):
        r = self.c["robin"].post(self.url, json={"upload": self.up("robin", ("first.pdf", LETTER2)), "files": ["first.pdf"]}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        doc = r.json()["added"][0]["doc"]
        r = self.c["robin"].post(self.url, json={"upload": self.up("robin", ("again.pdf", LETTER2)), "files": ["again.pdf"]}, headers=H)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertTrue(r.json()["detail"].startswith("again.pdf is already here: first, "), r.json())
        (k,) = r.json()["known"]
        self.assertEqual((k["file"], k["doc"], k["title"]), ("again.pdf", doc, "first"))

    def test_an_upload_not_the_profiles_or_a_file_not_in_it(self):
        other = prof.create_profile(db, "Kit (fictional)", owner_id=self.uid["robin"])
        theirs = uploads.create(db, other, self.uid["robin"])
        uploads.add_file(db, other, theirs, "a.pdf", io.BytesIO(LETTER3))
        uploads.finish(db, other, theirs)
        before = self.rows()
        for body, status, said in (({"upload": theirs, "files": ["a.pdf"]}, 404, "No such upload."),
                                   ({"upload": 10 ** 9, "files": ["a.pdf"]}, 404, "No such upload."),
                                   ({"upload": self.up("robin", ("a.pdf", LETTER3)), "files": ["b.pdf"]}, 400,
                                    "That upload doesn't hold b.pdf."),
                                   ({"upload": 1, "files": []}, 422, None), ({"upload": 1, "files": ["x" * 1025]}, 422, None),
                                   ({"upload": 1, "files": ["a.pdf"], "title": "t" * 201}, 422, None),
                                   ({"upload": 1, "files": ["a.pdf"], "at": "2" * 33}, 422, None),
                                   ({"upload": 2 ** 63, "files": ["a.pdf"]}, 404, "Not found.")):   # past SQLite's integers (main: 404)
            r = self.c["robin"].post(self.url, json=body, headers=H)
            self.assertEqual(r.status_code, status, (body, r.text))
            if said:
                self.assertEqual(r.json()["detail"], said)
        self.assertEqual(self.rows()["documents"], before["documents"])

    def test_a_double_tap_adds_once(self):
        body = {"upload": self.up("robin", ("t.pdf", LETTER7)), "files": ["t.pdf"]}
        a = self.c["robin"].post(self.url, json=body, headers={**H, "X-Sanguity-Once": "k1400"})
        b = self.c["robin"].post(self.url, json=body, headers={**H, "X-Sanguity-Once": "k1400"})
        self.assertEqual((a.status_code, b.status_code, a.json(), b.headers.get("x-sanguity-repeat")), (201, 201, b.json(), "1"))
        again = self.c["robin"].post(self.url, json={"upload": self.up("robin", ("t.pdf", LETTER7)), "files": ["t.pdf"]}, headers=H)
        self.assertEqual(again.status_code, 409)



LETTER8, LETTER9, LETTER10 = letter("An eighth fictional letter"), letter("A ninth fictional letter"), letter("A tenth one")
BILL_PDF = letter("A fictional bill from Harbor Imaging")


class Deleting(unittest.TestCase):
    """DELETE …/documents/{doc} (Task 7): a document added on its own (an Add's, or a letter or document typed in alone)
    deleted with every copy of it (its record, its row, its text, its upload's sealed file), logged as "documents"
    {"change": "delete"}; one that came with an import holding other records, or a bill's file, refused in words; an
    editor's alone."""

    @classmethod
    def setUpClass(cls):
        cls.uid = {}
        for n in ROLES:
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=PW)[0]
        cls.robin = {"id": cls.uid["robin"], "username": "robin"}
        cls.pid = prof.create_profile(db, "Jo (fictional)", owner_id=cls.uid["robin"])
        for n, role in ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        cls.c = {}
        for n in ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c
        # a portal-style dataset first (a dataset replaces every import): a letter, with a visit beside it
        folder = os.path.join(TMP, "deleting-set")
        os.makedirs(folder)
        with open(os.path.join(folder, "portal.pdf"), "wb") as f:
            f.write(LETTER9)
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": 1, "t": "2026-10-26T09:00:00", "k": "letter", "title": "Portal letter"},
                                  {"id": 2, "t": "2026-10-26T10:00:00", "k": "visit", "title": "Office visit"}],
                       "details": {"1": {"type": "file", "url": "portal.pdf"}}, "labs": [], "costs": []}, f)
        prof.import_dataset(db, cls.pid, folder)
        cls.portal = db.execute("SELECT id FROM documents WHERE profile_id=?", (cls.pid,)).fetchone()["id"]
        # typed in: a letter alone; a letter with a visit in one save; a bill's file (named by a bill on Costs)
        cls.alone = cls.typed([{"kind": "document", "date": "2026-07-01", "title": "Referral letter", "doctype": "letter"}], LETTER10)
        cls.with_visit = cls.typed([{"kind": "visit", "date": "2026-07-02", "title": "Annual exam (fictional)"},
                                    {"kind": "document", "date": "2026-07-02", "title": "Exam letter"}], LETTER8 + b"\n% visit\n")
        cls.bill_import = None
        cls.bill = cls.typed([{"kind": "document", "date": "2027-02-01", "title": "Bill: Harbor Imaging"}], BILL_PDF)
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/costs/bills", headers=H, json={
            "service": "2027-02-01", "provider": "Harbor Imaging (fictional)", "amount": 500, "file_import": cls.bill_import})
        assert r.status_code == 201, r.text

    @classmethod
    def typed(cls, items, data):
        """A save of records typed in (routes_manual), the document's file sent first as an upload: its document's id."""
        up = uploads.create(db, cls.pid, cls.uid["robin"])
        uploads.add_file(db, cls.pid, up, "file.pdf", io.BytesIO(data))
        uploads.finish(db, cls.pid, up)
        items = [{**x, "upload": str(up), "file": "file.pdf"} if x["kind"] == "document" else x for x in items]
        r = cls.c["robin"].post(f"/api/profiles/{cls.pid}/manual", json={"save": True, "keep_duplicates": True, "items": items}, headers=H)
        assert r.status_code == 200, r.text
        cls.bill_import = r.json()["import_id"]
        return db.execute("SELECT id FROM documents WHERE import_id=?", (r.json()["import_id"],)).fetchone()["id"]

    @classmethod
    def tearDownClass(cls):   # as Adding's: Backfill's doc_sha.step sees only its own documents
        db.execute("DELETE FROM document_text WHERE doc_id IN (SELECT id FROM documents WHERE profile_id=?)", (cls.pid,))
        db.execute("DELETE FROM documents WHERE profile_id=?", (cls.pid,))

    def add(self, name, data):
        up = uploads.create(db, self.pid, self.uid["robin"])
        uploads.add_file(db, self.pid, up, name, io.BytesIO(data))
        uploads.finish(db, self.pid, up)
        added = doc_add.add(db, self.pid, self.robin, up, [name])["added"][0]
        db.execute("INSERT INTO document_text(doc_id, state, tries, at, body) VALUES(?, 'found', 1, 0, ?)",
                   (added["doc"], crypto.enc("FICTIONAL")))
        path = crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (added["doc"],)).fetchone()["path"])
        self.assertTrue(os.path.isfile(path))
        return added, path

    def gone(self, added, path):
        for table, col in (("documents", "id"), ("document_text", "doc_id")):
            self.assertIsNone(db.execute(f"SELECT 1 FROM {table} WHERE {col}=?", (added["doc"],)).fetchone(), table)
        self.assertIsNone(db.execute("SELECT 1 FROM events WHERE id=?", (added["event"],)).fetchone())
        self.assertIsNone(db.execute("SELECT 1 FROM imports WHERE id=?", (added["import"],)).fetchone())
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.dirname(path)))   # the upload's folder, every copy of the file
        self.assertNotIn(added["doc"], {d["doc"] for d in documents.listing(db, self.pid)["docs"]})

    def last(self):
        r = db.execute("SELECT action, detail FROM activity WHERE profile_id=? ORDER BY id DESC LIMIT 1", (self.pid,)).fetchone()
        return r["action"], json.loads(crypto.dec(r["detail"]))

    def url(self, doc):
        return f"/api/profiles/{self.pid}/documents/{doc}"

    def state(self):
        return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (self.pid,)).fetchone()[0]
                for t in ("imports", "events", "documents")}

    def test_delete_removes_every_copy(self):
        added, path = self.add("gone.pdf", LETTER8)
        r = self.c["eddie"].delete(self.url(added["doc"]), headers=H)
        self.assertEqual((r.status_code, r.json()), (200, {"deleted": added["doc"]}))
        self.gone(added, path)
        self.assertEqual(self.last(), ("documents", {"change": "delete", "count": 1}))   # no title, no name

    def test_undo_of_its_import_does_the_same(self):
        added, path = self.add("undone.pdf", LETTER8 + b"\n% undone\n")
        history.undo(db, self.pid, added["import"], self.robin)
        self.gone(added, path)
        action, detail = self.last()
        self.assertEqual((action, detail["import"], detail["label"]), ("undo", added["import"], "Added on Documents"))

    def test_another_import_s_document_isnt_deleted(self):
        before = self.state()
        r = self.c["robin"].delete(self.url(self.portal), headers=H)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"], "This came with an import from Sanguity data file that holds other records, "
                                             "so it can't be deleted on its own. Hide keeps it out of sight.")
        r = self.c["robin"].delete(self.url(self.with_visit), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "This came with an import from Typed in that holds "
                         "other records, so it can't be deleted on its own. Hide keeps it out of sight."))
        r = self.c["robin"].delete(self.url(self.bill), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]),
                         (409, "This is the file of a bill or payment on Costs, so it can't be deleted here."))
        self.assertEqual(self.state(), before)

    def test_its_corrected_title_and_date_go_with_it_and_do_not_come_back(self):   # (#1398)
        data = LETTER8 + b"\n% corrected\n"
        added, _ = self.add("fix.pdf", data)
        with dbm.transaction(db):
            edits.add(db, self.pid, self.uid["robin"], "rename", added["event"], title="Dr Okafor's letter (fictional)")
            edits.add(db, self.pid, self.uid["robin"], "date", added["event"], t="2026-03-04T09:00:00")
        mine = lambda: db.execute("SELECT COUNT(*) FROM edits WHERE profile_id=? AND action IN ('rename', 'date')",
                                  (self.pid,)).fetchone()[0]
        self.assertEqual(mine(), 2)
        self.c["eddie"].delete(self.url(added["doc"]), headers=H)
        self.assertEqual(mine(), 0)
        again, _ = self.add("fix.pdf", data)
        served = json.loads(records.served(db, self.pid))
        (now,) = [e for e in served["events"] if e.get("id") == again["event"]]
        self.assertEqual(now["title"], "fix")
        self.assertNotIn("Okafor", json.dumps(served))
        self.assertFalse(now["t"].startswith("2026-03-04"))

    def test_a_merge_never_takes_a_document_out_of_the_list(self):
        one, _ = self.add("letter a.pdf", LETTER8 + b"\n% merge a\n")
        two, _ = self.add("letter b.pdf", LETTER8 + b"\n% merge b\n")
        shown = lambda: {d["doc"] for d in documents.listing(db, self.pid)["docs"]}
        visit = next(e["id"] for e in json.loads(records.served(db, self.pid))["events"] if e["k"] == "visit")
        for into, words in ((one["event"], "Each of these records holds a document"), (visit, "The other record holds a document")):
            r = self.c["robin"].post(f"/api/profiles/{self.pid}/edits", headers=H, json={"event": into, "action": "merge", "other": two["event"]})
            self.assertEqual(r.status_code, 400, r.text)
            self.assertIn(words, r.json()["detail"])
            # one made before such were refused stays, and says that a document isn't shown; undone, it's back
            with dbm.transaction(db):
                keys = [edits.event_key(db, self.pid, i) for i in (into, two["event"])]
                old = edits._insert(db, self.pid, self.uid["robin"], "merge", keys[0], {"was": {}, "other": {}}, keys[1])
                records._bump(db, self.pid)
            self.assertNotIn(two["doc"], shown())
            x = next(x for x in json.loads(records.served(db, self.pid))["edits"] if x["id"] == old)
            self.assertEqual((x["found"], x.get("hides")), (True, True))
            with dbm.transaction(db):
                edits.remove(db, self.pid, old)
            self.assertLessEqual({one["doc"], two["doc"]}, shown())
        # a record with no document into one that has one: merged, and it's still listed
        with dbm.transaction(db):
            kept, _ = edits.add(db, self.pid, self.uid["robin"], "merge", one["event"], other_id=visit)
        self.assertLessEqual({one["doc"], two["doc"]}, shown())
        self.assertNotIn("hides", next(x for x in json.loads(records.served(db, self.pid))["edits"] if x["id"] == kept))
        with dbm.transaction(db):
            edits.remove(db, self.pid, kept)
        # two copies of one file (from two imports): merged, as nothing is lost
        with dbm.transaction(db):
            db.execute("UPDATE documents SET path=(SELECT path FROM documents WHERE id=?), sha=NULL WHERE id=?", (one["doc"], two["doc"]))
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/edits", headers=H, json={"event": one["event"], "action": "merge", "other": two["event"]})
        self.assertEqual(r.status_code, 201, r.text)
        hides = lambda: [x.get("hides") for x in json.loads(records.served(db, self.pid))["edits"] if x["action"] == "merge"]   # noqa: E731
        self.assertEqual(hides(), [None])
        # merged before either file's hash was worked out: right as soon as it is
        with dbm.transaction(db):
            db.execute("UPDATE documents SET sha=NULL WHERE id IN (?, ?)", (one["doc"], two["doc"]))
            records._bump(db, self.pid)
        self.assertEqual(hides(), [True])
        while doc_sha.step(db):
            pass
        self.assertEqual(hides(), [None])

    def test_listing_says_which_can_be_deleted(self):
        added, _ = self.add("listed.pdf", LETTER8 + b"\n% listed\n")
        got = {d["doc"]: d["delete"] for d in documents.listing(db, self.pid)["docs"]}
        self.assertEqual({k: got[k] for k in (added["doc"], self.alone, self.with_visit, self.portal, self.bill)},
                         {added["doc"]: "ok", self.alone: "ok", self.with_visit: "import", self.portal: "import",
                          self.bill: "bill"})
        self.assertEqual(set(got.values()) - {"ok", "import", "bill", "linked"}, set())

    def test_a_letter_typed_in_alone_is_deleted(self):
        doc = self.typed([{"kind": "document", "date": "2026-07-03", "title": "Another letter", "doctype": "letter"}],
                         LETTER8 + b"\n% typed alone\n")
        db.execute("INSERT INTO document_text(doc_id, state, tries, at, body) VALUES(?, 'found', 1, 0, ?)", (doc, crypto.enc("FICTIONAL")))
        path = crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()["path"])
        r = self.c["robin"].delete(self.url(doc), headers=H)
        self.assertEqual((r.status_code, r.json()), (200, {"deleted": doc}))
        for table, col in (("documents", "id"), ("document_text", "doc_id")):
            self.assertIsNone(db.execute(f"SELECT 1 FROM {table} WHERE {col}=?", (doc,)).fetchone(), table)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.dirname(path)))   # its upload's folder

    def bill_of(self, title, data):
        """A document typed in alone, then named as a bill's file on Costs: its document's id."""
        doc = self.typed([{"kind": "document", "date": "2027-03-01", "title": title}], data)
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/costs/bills", headers=H, json={
            "service": "2027-03-01", "provider": "Harbor Imaging (fictional)", "amount": 75, "file_import": self.bill_import})
        self.assertEqual(r.status_code, 201, r.text)
        return doc

    def test_a_bill_s_file_marked_a_key_document_isnt_deleted(self):   # its Kind says "key", never "bill"
        doc = self.bill_of("Bill: marked key", BILL_PDF + b"\n% key\n")
        event = db.execute("SELECT id FROM events WHERE import_id=?", (self.bill_import,)).fetchone()["id"]
        r = self.c["robin"].put(f"/api/profiles/{self.pid}/keydocs", json={"event": event, "kind": "other"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        listed = {d["doc"]: d for d in documents.listing(db, self.pid)["docs"]}[doc]
        self.assertEqual((listed["kind"], listed["delete"]), ("key", "bill"))
        path = crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()["path"])
        before = self.state()
        r = self.c["robin"].delete(self.url(doc), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, doc_add.BILL_WORDS))
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(path))

    def test_a_bill_added_meanwhile_is_found_under_the_lock(self):   # asked again in the undo's transaction
        doc = self.bill_of("Bill: meanwhile", BILL_PDF + b"\n% meanwhile\n")
        path = crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()["path"])
        real, calls = doc_add.why_not, []

        def stale(db_, pid, doc_list):   # the first ask read before the bill was saved
            calls.append(1)
            return {d: "ok" for d in doc_list} if len(calls) == 1 else real(db_, pid, doc_list)
        before = self.state()
        with mock.patch.object(doc_add, "why_not", stale):   # weakened: a race
            r = self.c["robin"].delete(self.url(doc), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, doc_add.BILL_WORDS))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(path))
        self.assertNotEqual(self.last()[0], "documents")

    def test_a_record_of_another_import_linking_it(self):
        """No route links a record of another import to an Add's document (each import's files get ids of their own,
        profiles.index_documents; a typed document naming an Add's upload file is a document of its own). Were one
        to (a record written so here), Delete refuses rather than leave its link with no file."""
        added, path = self.add("linked.pdf", LETTER8 + b"\n% linked\n")
        url = json.loads(crypto.dec(db.execute("SELECT detail FROM events WHERE id=?", (added["event"],)).fetchone()["detail"]))["url"]
        with dbm.transaction(db):
            records.store(db, self.pid, {"events": [{"id": 1, "t": "2026-07-04T09:00:00", "k": "visit", "title": "Visit (fictional)"}],
                                         "details": {"1": {"type": "file", "url": url}}, "labs": [], "costs": []}, "manual", fmt="manual")
        self.assertEqual(len({d["doc"]: d for d in documents.listing(db, self.pid)["docs"]}[added["doc"]]["events"]), 2)
        self.assertEqual({d["doc"]: d["delete"] for d in documents.listing(db, self.pid)["docs"]}[added["doc"]], "linked")
        before = self.state()
        r = self.c["robin"].delete(self.url(added["doc"]), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, doc_add.LINKED_WORDS))
        self.assertEqual(self.state(), before)
        self.assertTrue(os.path.isfile(path))

    def test_a_typed_document_naming_an_adds_file_is_its_own(self):
        added, path = self.add("shared.pdf", LETTER8 + b"\n% shared\n")
        up = int(os.path.basename(os.path.dirname(path)))
        (rel,) = uploads.manifest(db, self.pid, up)   # the Add's own upload, ready, holding the document's file
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/manual", json={"save": True, "keep_duplicates": True, "items": [
            {"kind": "document", "date": "2026-07-05", "title": "Same file typed", "upload": str(up), "file": rel}]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        other = db.execute("SELECT id FROM documents WHERE import_id=?", (r.json()["import_id"],)).fetchone()["id"]
        self.assertNotEqual(other, added["doc"])
        self.assertEqual({d["doc"]: d["delete"] for d in documents.listing(db, self.pid)["docs"]}[added["doc"]], "ok")
        self.assertEqual(self.c["robin"].delete(self.url(added["doc"]), headers=H).status_code, 200)
        self.assertTrue(os.path.isfile(path))   # still the other document's: its upload kept (history._still_used)
        self.assertEqual(self.c["robin"].get(self.url(other)).status_code, 200)

    def test_roles_and_strangers(self):
        added, path = self.add("kept.pdf", LETTER8 + b"\n% roles\n")
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            r = (self.c[who] if who else TestClient(main.app)).delete(self.url(added["doc"]), headers=H)
            self.assertEqual(r.status_code, want, who)
        self.assertTrue(os.path.isfile(path))
        for doc in ("no-such-document", "x" * 200):
            r = self.c["robin"].delete(self.url(doc), headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such document."), doc)
        other = prof.create_profile(db, "Kim (fictional)", owner_id=self.uid["robin"])
        r = self.c["robin"].delete(f"/api/profiles/{other}/documents/{added['doc']}", headers=H)   # another profile's id
        self.assertEqual(r.status_code, 404)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(self.c["robin"].delete(self.url(added["doc"]), headers=H).status_code, 200)
        r = self.c["robin"].delete(self.url(added["doc"]), headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "No such document."))   # already deleted


if __name__ == "__main__":
    unittest.main(verbosity=2)
