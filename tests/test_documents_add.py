#!/usr/bin/env python3
"""Adding documents on the Documents page (documents 2, #1400): schema step DOC-1's documents.sha, a keyed hash of
each document's stored bytes (server/doc_sha.py), so the same file added again is found; keyed by the pepper, so it
says nothing of the file to someone holding only the database, and stays the same across a rotation of the data key;
one PDF of photos as pages (pdfdoc.from_jpegs); and each added file's checks (server/doc_add.py): its size before a
byte is read, its type by its bytes, a PDF opened in a process of its own, a picture stripped of its metadata.
Fictional data only.

  python3 tests/test_documents_add.py
"""
import base64, contextlib, hashlib, io, json, os, random, struct, sys, tempfile, time, unittest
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

from server import atrest, config, crypto, db as dbm, doc_add, doc_sha, journal_photos, main, ocr, pdfdoc, profiles as prof  # noqa: E402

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
            with mock.patch.object(ocr, "pdf_count", return_value=got), self.assertRaises(doc_add.Refused) as r:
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
        with mock.patch.object(ocr, "_pdf_pages", spy):
            self.assertEqual(ocr.pdf_count(pdfdoc.from_jpegs([(SCAN, 0)] * 3)), 3)
        self.assertEqual(sent, [{"count": 3}])   # no page rendered

    def test_pdf_count_says_unreadable_when_the_child_says_nothing_in_time(self):
        hung = "import sys, time\nsys.stdin.buffer.read()\ntime.sleep(30)\n"   # a reader that never says a word
        started = time.monotonic()
        with mock.patch.object(ocr, "_PDF_READER", hung):
            self.assertEqual(ocr.pdf_count(LETTER, seconds=0.01), "unreadable")
        self.assertLess(time.monotonic() - started, 10)   # stopped at its deadline (at least a second), never waited out
        noisy = "import sys\nsys.stdin.buffer.read()\nprint('not json')\n"
        with mock.patch.object(ocr, "_PDF_READER", noisy):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
