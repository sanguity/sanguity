#!/usr/bin/env python3
"""Searchable scanned documents (#1129; server/ocr.py, server/routes_ocr.py): a scanned picture or PDF read in the
background and found by the Timeline's search and the palette's, its text encrypted and never part of the records; a
PDF's own text used instead of recognition; a blank one marked so and not read again; the page and time caps said; a
stop in the middle; and the languages: importing a language file (its name, size and shape checked, then tried),
using it, removing it, and downloading one only while that's turned on, through Outside connections.

Tesseract is stood in for by tests/fake_tesseract.py. With SANGUITY_TEST_TESSERACT (a real tesseract) and
SANGUITY_TEST_TESSDATA (a folder with eng.traineddata), the real one reads the fixtures too: CI's Docker job runs
RealTesseract in the built image, with the image's Tesseract and English (#1178). Fictional data only.

  python3 tests/test_ocr.py
  SANGUITY_TEST_TESSERACT=/usr/bin/tesseract python3 tests/test_ocr.py RealTesseract   (in the image, without httpx)
"""
import contextlib, http.server, io, json, os, shutil, struct, subprocess, sys, tempfile, threading, time, unittest, zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-ocr-test-")
FX = os.path.join(ROOT, "tests", "fixtures", "ocr")
FAKE_DATA = os.path.join(TMP, "tessdata")
CONTROL = os.path.join(TMP, "fake.json")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), CONNECT_ALLOW_HTTP="1",
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "tesseract"), SANGUITY_TESSDATA=FAKE_DATA)
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)


def shaped(extra=b""):
    """Bytes shaped as a language file is: 24 parts, two of them present."""
    return struct.pack("<i", 24) + struct.pack("<24q", *([-1] * 22 + [196, 300])) + b"\0" * 200 + extra


def parts_of(data):
    """{part: its bytes} of a language file."""
    n = struct.unpack("<i", data[:4])[0]
    starts = struct.unpack(f"<{n}q", data[4:4 + 8 * n])
    order = sorted((st, i) for i, st in enumerate(starts) if st != -1)
    return {i: data[st:(order[k + 1][0] if k + 1 < len(order) else len(data))] for k, (st, i) in enumerate(order)}


def with_config(data, config):
    """A language file with config (bytes) as its part 0, its settings, before its other parts."""
    parts = {**parts_of(data), 0: config}
    n, at, starts, body = 24, 4 + 8 * 24, [-1] * 24, b""
    for i in sorted(parts):
        starts[i], at, body = at, at + len(parts[i]), body + parts[i]
    return struct.pack("<i", n) + struct.pack(f"<{n}q", *starts) + body


def png_header(w, h):   # a PNG's signature and IHDR: as far as anything reads before decoding it
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0) + b"\0" * 64


def jpeg_header(w, h):
    return b"\xff\xd8\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + b"\0" * 9 + b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\0" * 64


def tiff_pages(n, w=520, h=60):
    """A little-endian TIFF header with n image file directories, each giving a page's width and height."""
    out = bytearray(b"II*\x00" + struct.pack("<I", 8))
    for k in range(n):
        at = len(out)
        nxt = at + 2 + 2 * 12 + 4 if k < n - 1 else 0
        out += struct.pack("<H", 2) + struct.pack("<HHII", 256, 4, 1, w) + struct.pack("<HHII", 257, 4, 1, h) + struct.pack("<I", nxt)
    return bytes(out)


with open(os.path.join(TMP, "bin", "tesseract"), "w") as f:   # the stand-in, as a program on its own
    f.write(f'#!/bin/sh\nexec "{sys.executable}" -I "{os.path.join(ROOT, "tests", "fake_tesseract.py")}" "{CONTROL}" "$@"\n')
os.chmod(os.path.join(TMP, "bin", "tesseract"), 0o755)
with open(os.path.join(FAKE_DATA, "eng.traineddata"), "wb") as f:
    f.write(shaped())

try:
    from fastapi.testclient import TestClient   # noqa: E402
except (ImportError, RuntimeError):   # (#1178) the image has no httpx (starlette raises RuntimeError): CI runs RealTesseract alone in it
    TestClient = None

from server import accounts, activity, backup, crypto, db as dbm, main, ocr, pdfdoc, profiles as prof, settings   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"ada": "an admin of the fictional install", "kim": "a viewer of one fictional profile", "lee": "an owner of another"}
WORD = "zinnwaldite"


def control(**kw):
    with open(CONTROL, "w", encoding="utf-8") as f:
        json.dump(kw, f)


def fixture(name):
    with open(os.path.join(FX, name), "rb") as f:
        return f.read()


def pbm():
    """scan.pbm's width, height and rows (1 = black, each row whole bytes)."""
    data = fixture("scan.pbm")
    _, size, bits = data.split(b"\n", 2)
    w, h = map(int, size.split())
    return w, h, bits


def pdf(pages):
    """A PDF of pages, each ("image", {its stream's entries}, data) drawn over the whole page, or ("text", words)."""
    objs = [None, None]   # 1: the catalog, 2: the pages
    kids = []
    for kind, *rest in pages:
        if kind == "image":
            entries, data = rest
            w, h = entries["/Width"], entries["/Height"]
            pw, ph = w * 72 / 200, h * 72 / 200
            objs.append(("<< /Type /XObject /Subtype /Image " + " ".join(f"{k} {v}" for k, v in entries.items())
                         + f" /Length {len(data)} >>", data))
            im = len(objs)
            draw = f"q {pw:.2f} 0 0 {ph:.2f} 0 0 cm /Im0 Do Q".encode()
            objs.append((f"<< /Length {len(draw)} >>", draw))
            objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.2f} {ph:.2f}] /Resources << /XObject << /Im0 {im} 0 R >> >> "
                        f"/Contents {len(objs)} 0 R >>")
        else:
            draw = f"BT /F1 12 Tf 72 700 Td ({rest[0]}) Tj ET".encode()
            objs.append((f"<< /Length {len(draw)} >>", draw))
            objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 << /Type /Font "
                        f"/Subtype /Type1 /BaseFont /Helvetica >> >> >> /Contents {len(objs)} 0 R >>")
        kids.append(len(objs))
    objs[0] = "<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, at = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        if isinstance(o, tuple):
            out += f"{i} 0 obj\n{o[0]}\nstream\n".encode() + o[1] + b"\nendstream\nendobj\n"
        else:
            out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def flate_1bit():   # a PDF's 1-bit grey: 0 is black, as a fax's scan is kept
    w, h, bits = pbm()
    return ("image", {"/Width": w, "/Height": h, "/ColorSpace": "/DeviceGray", "/BitsPerComponent": 1, "/Filter": "/FlateDecode"},
            zlib.compress(bits.translate(bytes(255 - i for i in range(256)))))


def flate_grey():   # 8-bit grey, as a phone's scanning app keeps it
    w, h, bits = pbm()
    row = (w + 7) // 8
    px = bytes(0 if bits[y * row + x // 8] >> (7 - x % 8) & 1 else 255 for y in range(h) for x in range(w))
    return ("image", {"/Width": w, "/Height": h, "/ColorSpace": "/DeviceGray", "/BitsPerComponent": 8, "/Filter": "/FlateDecode"},
            zlib.compress(px))


def jpeg():
    w, h, _ = pbm()
    return ("image", {"/Width": w, "/Height": h, "/ColorSpace": "/DeviceGray", "/BitsPerComponent": 8, "/Filter": "/DCTDecode"},
            fixture("scan.jpg"))


def text_pdf():
    doc = pdfdoc.Document(title="A typed letter")
    page = doc.page()
    page.text(50, 740, f"A typed letter about {WORD}, with text of its own, so nothing is recognised", size=12)
    return doc.output()


DOCS = {   # file name: (its bytes, the record's title); sealed.pdf is kept sealed, as an imported document is
    "scan.png": (fixture("scan.png"), "Scanned letter"),
    "blank.png": (fixture("blank.png"), "Blank page"),
    "broken.jpg": (b"not really a picture " * 3, "Broken picture"),
    "fax.pdf": (pdf([flate_1bit()]), "Faxed report"),
    "grey.pdf": (pdf([flate_grey()]), "Phone scan"),
    "photo.pdf": (pdf([jpeg()]), "Photographed letter"),
    "typed.pdf": (text_pdf(), "Typed letter"),
    "sealed.pdf": (pdf([flate_1bit()]), "Sealed scan"),
    "notes.txt": (b"plain text, never read", "A text file"),
}


def dataset(folder, docs):
    os.makedirs(folder)
    events, details = [], {}
    for i, (name, (data, title)) in enumerate(docs.items(), 1):
        path = os.path.join(folder, name)
        if name.startswith("sealed"):
            crypto.write_file(path, data)
        else:
            with open(path, "wb") as f:
                f.write(data)
        events.append({"id": i, "t": f"2025-0{1 + i % 9}-1{i % 9}T10:00:00", "k": "document", "title": title})
        details[str(i)] = {"type": "file", "url": name}
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"events": events, "details": details, "labs": [], "costs": []}, f)


class Ocr(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        control(log=os.path.join(TMP, "runs.log"))
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):   # the tests read, not the thread
            cls.ctx = TestClient(main.app).__enter__()
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=PW[n], is_admin=n == "ada")[0] for n in PW}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=uid["ada"])
        cls.other = prof.create_profile(db, "Sam (fictional)", owner_id=uid["lee"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid["kim"], cls.pid))
        ocr._wake.clear()
        dataset(os.path.join(TMP, "set"), DOCS)
        prof.import_dataset(db, cls.pid, os.path.join(TMP, "set"))
        cls.woken = ocr._wake.is_set()
        cls.ids = {r["title"]: r["id"] for r in (json.loads(main.records.page(db, cls.pid)[0]))["events"]}
        cls.docs = {}
        for r in db.execute("SELECT id, path FROM documents WHERE profile_id=?", (cls.pid,)):
            cls.docs[os.path.basename(crypto.dec(r["path"]))] = r["id"]
        cls.status_before = ocr.status(db)["pass"]
        while ocr.step(db):
            pass
        db.close()
        cls.c = {}
        for n in PW:
            cls.c[n] = TestClient(main.app)
            assert cls.c[n].post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200
        db = dbm.connect()   # an admin with an authenticator app (admins need a second factor), once signed in
        db.execute("UPDATE users SET totp_secret=? WHERE username='ada'", (crypto.enc("JBSWY3DPEHPK3PXP"),))
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def row(self, name):
        db = dbm.connect()
        try:
            return db.execute("SELECT * FROM document_text WHERE doc_id=?", (self.docs[name],)).fetchone()
        finally:
            db.close()

    def search(self, q, who="ada", pid=None):
        return self.c[who].post(f"/api/profiles/{pid or self.pid}/documents/search", json={"q": q}, headers=H)

    # ------------------------------------------------------------ reading

    def test_a_import_wakes_the_reader_and_the_pass_counts_every_document(self):
        self.assertTrue(self.woken, "the import's documents wake the thread once it's saved")
        before = self.status_before
        self.assertEqual((before["total"], before["read"], before["waiting"]), (8, 0, 8), "the text file isn't one to read")
        r = self.c["ada"].get("/api/settings/install/ocr")
        self.assertEqual(r.status_code, 200, r.text)
        p = r.json()["pass"]
        self.assertEqual((p["total"], p["read"], p["waiting"], p["found"], p["none"], p["failed"]), (8, 8, 0, 6, 1, 1))
        self.assertTrue(r.json()["available"])
        self.assertEqual(self.c["kim"].get("/api/settings/install/ocr").status_code, 403, "an admin's alone")

    def test_b_a_scanned_picture_is_read_and_its_text_kept_encrypted(self):
        r = self.row("scan.png")
        self.assertEqual((r["state"], r["source"], r["langs"], r["tries"]), ("found", "ocr", "eng", 1))
        self.assertTrue(r["body"].startswith(crypto.FIELD), "encrypted at rest")
        self.assertIn(WORD, crypto.dec(r["body"]))
        db = dbm.connect()
        try:
            self.assertNotIn(WORD.encode(), main.records.page(db, self.pid)[0], "never part of the records")
        finally:
            db.close()

    def test_c_scanned_pdfs_are_read_from_their_pictures(self):
        for name in ("fax.pdf", "grey.pdf", "photo.pdf", "sealed.pdf"):
            r = self.row(name)
            self.assertEqual((r["state"], r["source"], r["pages"], r["read"], r["capped"]), ("found", "ocr", 1, 1, None), name)
            self.assertIn(WORD, crypto.dec(r["body"]), name)
        with open(os.path.join(TMP, "runs.log"), encoding="utf-8") as f:
            runs = [json.loads(x) for x in f]
        self.assertTrue(any("--dpi" in a and a[a.index("--dpi") + 1] == "200" for a in runs), "its resolution from the page's size")

    def test_d_a_pdf_with_its_own_text_uses_it_not_recognition(self):
        r = self.row("typed.pdf")
        self.assertEqual((r["state"], r["source"], r["read"]), ("found", "layer", 1))
        self.assertIn("with text of its own", crypto.dec(r["body"]))

    def test_e_blank_and_broken_are_marked_and_not_read_again(self):
        self.assertEqual(self.row("blank.png")["state"], "none")
        self.assertEqual((self.row("broken.jpg")["state"], self.row("broken.jpg")["why"]), ("failed", "unreadable"))
        self.assertIsNone(self.row("notes.txt"), "a text file isn't read")
        db = dbm.connect()
        try:
            self.assertFalse(ocr.step(db), "nothing is left to read: neither is tried again")
        finally:
            db.close()

    def test_f_search_finds_the_scanned_documents_records(self):
        r = self.search("Letter about  ZINNWALD")
        self.assertEqual(r.status_code, 200, r.text)
        found = set(r.json()["events"])
        want = {self.ids[t] for t in ("Scanned letter", "Faxed report", "Phone scan", "Photographed letter", "Sealed scan", "Typed letter")}
        self.assertEqual(found, want, "spaces and capitals as the Timeline's search takes them")
        self.assertEqual(self.search("text of its own").json()["events"], [self.ids["Typed letter"]])
        self.assertEqual(self.search("zi").json()["events"], [], "three letters or more")
        self.assertEqual(self.search("no such words anywhere").json()["events"], [])
        self.assertEqual(self.search(WORD, "kim").status_code, 200, "a viewer searches")
        self.assertEqual(self.search(WORD, "lee").status_code, 404, "not someone else's profile")
        self.assertEqual(self.search(WORD, "lee", self.other).json()["events"], [], "nor finds this one's from theirs")

    def test_g_a_documents_text_for_its_drawer(self):
        url = f"/api/profiles/{self.pid}/document-text/"
        r = self.c["kim"].get(url + self.docs["scan.png"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["state"], r.json()["source"]), ("found", "ocr"))
        self.assertIn(WORD, r.json()["text"])
        self.assertEqual(self.c["kim"].get(url + self.docs["blank.png"]).json()["state"], "none")
        self.assertEqual(self.c["kim"].get(url + self.docs["notes.txt"]).json()["state"], "not_read")
        self.assertEqual(self.c["lee"].get(url + self.docs["scan.png"]).status_code, 404, "not someone else's profile")
        self.assertEqual(self.c["lee"].get(f"/api/profiles/{self.other}/document-text/" + self.docs["scan.png"]).status_code, 404)

    def test_h_large_pdfs_are_capped_by_pages_and_time(self):
        path = os.path.join(TMP, "long.pdf")
        with open(path, "wb") as f:
            self.assertEqual((ocr.MAX_PAGES, ocr.MAX_SECONDS), (20, 300), "a phone alone reads more, and for longer")
            f.write(pdf([flate_1bit()] * (ocr.MAX_PAGES + 5)))
        got = ocr.read(path, "pdf")
        self.assertEqual((got["state"], got["pages"], got["read"], got["capped"]), ("found", ocr.MAX_PAGES + 5, ocr.MAX_PAGES, "pages"))
        with open(path, "wb") as f:
            f.write(pdf([flate_1bit()] * 4))
        control(sleep=1.2)
        try:
            with mock.patch.object(ocr, "MAX_SECONDS", 3):
                got = ocr.read(path, "pdf")
        finally:
            control(log=os.path.join(TMP, "runs.log"))
        self.assertEqual((got["state"], got["pages"], got["capped"]), ("found", 4, "time"))
        self.assertLess(got["read"], 4)

    def test_i_a_stop_in_the_middle_reads_it_again_twice_at_most(self):
        db = dbm.connect()
        try:
            doc = self.docs["scan.png"]
            db.execute("UPDATE document_text SET state='reading', tries=1, body=NULL WHERE doc_id=?", (doc,))
            ocr.recover(db)
            self.assertTrue(ocr.step(db), "read again after one stop")
            self.assertEqual((self.row("scan.png")["state"], self.row("scan.png")["tries"]), ("found", 2))
            db.execute("UPDATE document_text SET state='reading', tries=2 WHERE doc_id=?", (doc,))
            ocr.recover(db)
            self.assertEqual((self.row("scan.png")["state"], self.row("scan.png")["why"]), ("failed", "stopped"))
            self.assertFalse(ocr.step(db))
            db.execute("DELETE FROM document_text WHERE doc_id=?", (doc,))
            self.assertTrue(ocr.step(db))
        finally:
            db.close()

    def test_j_the_thread_reads_what_it_is_woken_for(self):
        db = dbm.connect()
        try:
            db.execute("DELETE FROM document_text WHERE doc_id=?", (self.docs["grey.pdf"],))
            ocr.start()
            try:
                ocr.wake()
                for _ in range(100):
                    if (self.row("grey.pdf") or {"state": None})["state"] == "found":
                        break
                    time.sleep(.1)
            finally:
                ocr.stop()
            self.assertEqual(self.row("grey.pdf")["state"], "found")
        finally:
            db.close()

    def test_k_off_without_tesseract(self):
        with mock.patch.object(ocr, "TESSERACT", "off"):
            self.assertFalse(ocr.available())
            self.assertFalse(self.c["ada"].get("/api/settings/install/ocr").json()["available"])

    def runs(self):
        with open(os.path.join(TMP, "runs.log"), encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def test_l_pictures_are_measured_from_their_own_headers_first(self):
        """(#1129's review) a picture's size is read from its own header (not a PDF's word for it) and one over
        MAX_PIXELS never reaches Tesseract; a TIFF of several pages is read a page at a time, MAX_PAGES at most; each
        run is memory-limited and writes no file whatever a language's settings say"""
        self.assertEqual([ocr.dimensions(fixture(n)) for n in ("scan.png", "scan.jpg", "scan.pbm")], [[(520, 60)]] * 3)
        self.assertEqual(ocr.dimensions(tiff_pages(3)), [(520, 60)] * 3)
        self.assertIsNone(ocr.dimensions(b"not a picture at all"))
        before = len(self.runs())
        for name, data in (("huge.png", png_header(10000, 9000)), ("huge.jpg", jpeg_header(9000, 9000)), ("huge.tif", tiff_pages(1, 9000, 9000))):
            path = os.path.join(TMP, name)
            with open(path, "wb") as f:
                f.write(data)
            self.assertEqual(ocr.read(path, name.rsplit(".", 1)[1])["why"], "too_big", name)
        w, h, _ = pbm()   # a PDF that says its picture is 520 by 60 when the JPEG in it is far bigger
        path = os.path.join(TMP, "lies.pdf")
        with open(path, "wb") as f:
            f.write(pdf([("image", {"/Width": w, "/Height": h, "/ColorSpace": "/DeviceGray", "/BitsPerComponent": 8, "/Filter": "/DCTDecode"},
                          jpeg_header(9000, 9000))]))
        self.assertEqual(ocr.read(path, "pdf")["state"], "none")
        self.assertEqual(len(self.runs()), before, "none of them reached Tesseract")
        path = os.path.join(TMP, "pages.tif")
        with open(path, "wb") as f:
            f.write(tiff_pages(3))
        with mock.patch.object(ocr, "MAX_PAGES", 2):
            got = ocr.read(path, "tif")
        # (#1477) its directories are walked to one past MAX_PAGES, so it has "more than" that many: no count
        self.assertEqual((got["state"], got["pages"], got["read"], got["capped"]), ("found", None, 2, "pages"))
        runs = self.runs()[before:]
        self.assertEqual([a[a.index("-c", a.index("tessedit_write_params_to_file=")) + 1] for a in runs],
                         ["tessedit_page_number=0", "tessedit_page_number=1"])
        self.assertTrue(all("debug_file=/dev/null" in a and "tessedit_write_params_to_file=" in a for a in runs))
        with mock.patch.object(ocr.subprocess, "run", wraps=ocr.subprocess.run) as run:
            ocr.read(os.path.join(TMP, "set", "scan.png"), "png")
        self.assertIs(run.call_args.kwargs["preexec_fn"], ocr._limited, "its address space limited")

    def test_lc_a_pictures_size_is_the_one_tesseracts_libraries_decode(self):
        """(#1477) a TIFF's size tags are read as libtiff reads them: the first of a repeated ImageWidth or ImageLength
        (keeping the last measured 40000 wide, then 1, as 1 wide), SHORT or LONG alone (a LONG8 was read as 4 bytes of
        its 8); a directory of more than 1,000 entries isn't a page, and no more than MAX_PAGES + 1 directories are
        walked. A GIF is as big as the larger of its screen and its first image, past its extension blocks, as
        Leptonica sizes it by the image."""
        def ifd(*entries, e="<"):
            body = b"".join(struct.pack(e + "HHI", tag, kind, 1) + (struct.pack(e + "H", v) + b"\0\0" if kind == 3 else
                                                                    struct.pack(e + "I", v) if kind == 4 else v)
                            for tag, kind, v in entries)
            return (b"II*\x00" if e == "<" else b"MM\x00*") + struct.pack(e + "I", 8) + struct.pack(e + "H", len(entries)) + body + b"\0" * 4

        def gif(screen, image, blocks=b""):
            return (b"GIF89a" + struct.pack("<HHBBB", *screen, 0x80, 0, 0) + b"\0" * 6 + blocks
                    + b"\x2c" + struct.pack("<HHHHB", 0, 0, *image, 0) + b"\x02\x02\x44\x01\x00\x3b")

        self.assertEqual(ocr.dimensions(ifd((256, 4, 40000), (256, 4, 1), (257, 4, 40000))), [(40000, 40000)])
        self.assertEqual(ocr.dimensions(ifd((256, 3, 520), (257, 4, 60), (256, 3, 1), (257, 3, 1), e=">")), [(520, 60)])
        self.assertIsNone(ocr.dimensions(ifd((256, 16, struct.pack("<I", 1)), (257, 4, 1))), "a LONG8 width")
        for kind in (1, 5, 8, 9, 13):   # BYTE, RATIONAL, SSHORT, SLONG, IFD: not a size
            self.assertIsNone(ocr.dimensions(ifd((256, 4, 520), (257, kind, struct.pack("<I", 60)))), kind)
        many = lambda n: ifd((256, 4, 520), (257, 4, 60), *[(300 + k, 4, 0) for k in range(n - 2)])   # noqa: E731
        self.assertEqual(ocr.dimensions(many(1000)), [(520, 60)])
        self.assertIsNone(ocr.dimensions(many(1001)))
        self.assertEqual(len(ocr.dimensions(tiff_pages(10_000))), ocr.MAX_PAGES + 1)
        self.assertEqual(ocr.dimensions(gif((1, 1), (40000, 40000))), [(40000, 40000)])
        self.assertEqual(ocr.dimensions(gif((300, 20), (10, 600), blocks=b"\x21\xf9\x04\0\0\0\0\0"
                                            b"\x21\xfe\x03abc\x02de\0")), [(300, 600)])
        self.assertEqual(ocr.dimensions(gif((520, 60), (520, 60))), [(520, 60)])
        self.assertIsNone(ocr.dimensions(b"GIF89a" + struct.pack("<HHBBB", 1, 1, 0, 0, 0) + b"\x21\xf9\x04\0\0\0\0\0\x3b"))
        before = len(self.runs())
        for name, data, why in (("twice.tif", ifd((256, 4, 40000), (256, 4, 1), (257, 4, 40000)), "too_big"),
                                ("long8.tif", ifd((256, 16, struct.pack("<I", 1)), (257, 4, 1)), "unreadable"),
                                ("screen.gif", gif((1, 1), (40000, 40000)), "too_big")):
            path = os.path.join(TMP, name)
            with open(path, "wb") as f:
                f.write(data)
            self.assertEqual(ocr.read(path, name.rsplit(".", 1)[1]), {"state": "failed", "why": why}, name)
        self.assertEqual(len(self.runs()), before, "none of them reached Tesseract")

        # 10,000 directories of 65,535 entries each, overlapping (36 bytes apart, each entry a third of 36 bytes: a next
        # directory's offset, the width and the height), so each walk read all their entries: refused at once
        n, dirs, step = 65_535, 10_000, 36
        data = bytearray(b"II*\x00" + struct.pack("<I", 8) + bytes(step * (dirs + n // 3 + 1) + 4))
        for k in range(dirs + n // 3 + 1):
            at = 8 + step * k
            data[at:at + step] = (struct.pack("<H", n) + struct.pack("<IHHI", 0, 1, 0, 0)
                                  + struct.pack("<HHIHH", 256, 3, 1, 520, 0) + struct.pack("<HHIH", 257, 3, 1, 60))
            data[at + step:at + step + 2] = struct.pack("<H", n)
        for k in range(dirs - 1):   # each directory's next offset is the first two fields of a later one's first entry
            at = 8 + step * k + 2 + 12 * n
            data[at:at + 4] = struct.pack("<I", 8 + step * (k + 1))
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        r = bounded.run(ocr.dimensions, bytes(data), cpu_seconds=1, seconds=20)
        self.assertTrue(r.ok, r)
        self.assertIsNone(r.value)

    def test_ld_every_frame_of_a_gif_is_measured(self):
        """(#1477, review) giflib reads every frame of a GIF (DGifSlurp), not its first alone, and holds them all at
        once: a 1x1 first frame and a 40000x40000 second one was measured 1x1. Each frame is measured, past its own
        colour table and image data, and a GIF is its frames stacked as one picture as wide as the widest, so frames
        each within MAX_PIXELS but more than it together are too big; one whose frames can't all be walked (cut short,
        or more blocks than GIF_BLOCKS) isn't read. A GIF of more than a megabyte of real image data is still measured,
        in little time."""
        def frame(w, h, table=False, data=b"\x02\x44\x01"):
            return (b"\x21\xf9\x04\0\0\0\0\0" + b"\x2c" + struct.pack("<HHHHB", 0, 0, w, h, 0x80 if table else 0)
                    + (b"\0" * 6 if table else b"") + b"\x02" + data + b"\0")

        def gif(*frames, screen=(1, 1), end=b"\x3b"):
            return b"GIF89a" + struct.pack("<HHBBB", *screen, 0x80, 0, 0) + b"\0" * 6 + b"".join(frames) + end

        self.assertEqual(ocr.dimensions(gif(frame(40000, 40000, table=True))), [(40000, 40000)])
        self.assertEqual(ocr.dimensions(gif(frame(1, 1), frame(40000, 40000, table=True))), [(40000, 40001)])
        # each frame at least the screen: 20x20, 30x20 and 20x500, 11,000 pixels, stacked 30 wide
        self.assertEqual(ocr.dimensions(gif(frame(1, 1), frame(30, 2), frame(10, 500), screen=(20, 20))), [(30, 367)])
        self.assertEqual(ocr.dimensions(gif(*[frame(2000, 2000)] * 10)), [(2000, 20000)])   # 40 million: within it
        self.assertEqual(ocr.dimensions(gif(*[frame(2000, 2000)] * 20)), [(2000, 40000)])   # 80 million: over
        self.assertIsNone(ocr.dimensions(gif(frame(1, 1), frame(40000, 40000), end=b"")[:-12]), "cut short in a frame")
        big = frame(520, 60, data=(b"\xff" + b"\0" * 255) * 8_000)   # 2 MB of image data, in 255-byte blocks
        self.assertEqual(ocr.dimensions(gif(big)), [(520, 60)])
        self.assertEqual(ocr.dimensions(gif(big, frame(520, 60))), [(520, 120)])
        with mock.patch.object(ocr, "GIF_BLOCKS", 100):   # weakened: a small block cap so a GIF past it is built quickly; the walk itself runs unmocked
            self.assertIsNone(ocr.dimensions(gif(frame(1, 1, data=b"\x01\0" * 100))))
            self.assertEqual(ocr.dimensions(gif(frame(1, 1, data=b"\x01\0" * 90))), [(1, 1)])
        before = len(self.runs())
        for frames in ([frame(1, 1), frame(40000, 40000)], [frame(2000, 2000)] * 20):   # one too big; too many together
            path = os.path.join(TMP, "frames.gif")
            with open(path, "wb") as f:
                f.write(gif(*frames))
            self.assertEqual(ocr.read(path, "gif"), {"state": "failed", "why": "too_big"}, len(frames))
        self.assertEqual(len(self.runs()), before, "neither reached Tesseract")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import bounded
        for crafted in (gif(frame(1, 1, data=b"\x01\0" * 40_000_000)), gif(*[frame(1, 1)] * 2_000_000)):
            r = bounded.run(ocr.dimensions, crafted, cpu_seconds=2, seconds=60)   # 80 MB of the smallest blocks, 46 MB of frames
            self.assertTrue(r.ok, r)
            self.assertIsNone(r.value)

    def test_lb_a_crafted_pnm_header_is_measured_in_linear_time(self):
        """(CodeQL py/redos) a document's content is anyone's (an upload's file, a connected source's server): a "png"
        that is P1 and " #" repeated backtracked exponentially in the PNM header's pattern, in the server's own process
        (the reading pass's thread, holding the interpreter), so it's measured in a child given 20 s"""
        self.assertEqual([ocr.dimensions(d) for d in (b"P1\n# made by a scanner\n#\n520 60\n", b"P2 # 12 34\n5 #x 1\n6\n",
                                                      b"P3\t7\r\n9 ", b"P1#c\n1 2\n")], [[(520, 60)], [(5, 6)], [(7, 9)], None])
        # a comment runs to its newline, as Leptonica reads it: not to a "\r", which measured this as 5x5
        self.assertEqual(ocr.dimensions(b"P4 #x\r5 5 \n30000 30000\n"), [(30000, 30000)])
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from server import ocr\n"
                "for d in (b'P1' + b' #' * 300, b'P1 1' + b' #' * 300): assert ocr.dimensions(d) is None")
        try:
            done = subprocess.run([sys.executable, "-c", code, ROOT], timeout=20, capture_output=True)
        except subprocess.TimeoutExpired:
            self.fail("a crafted PNM header wasn't measured in 20 s")
        self.assertEqual(done.returncode, 0, done.stderr.decode()[-400:])

    def test_la_a_document_read_by_its_text_is_logged_as_opened(self):
        c = TestClient(main.app)   # a sign-in of its own: once a session, as opening a document is logged
        self.assertEqual(c.post("/api/login", json={"username": "kim", "password": PW["kim"]}, headers=H).status_code, 200)
        doc = self.docs["photo.pdf"]
        self.assertEqual(c.get(f"/api/profiles/{self.pid}/document-text/{self.docs['blank.png']}").json()["state"], "none")
        db = dbm.connect()
        try:
            seen = lambda d: [crypto.dec(r["detail"]) for r in db.execute(   # noqa: E731
                "SELECT detail FROM activity WHERE action='document' AND profile_id=? AND item=?", (self.pid, d))]
            self.assertEqual(seen(self.docs["blank.png"]), [], "no text, nothing read")
            self.assertEqual(c.get(f"/api/profiles/{self.pid}/document-text/{doc}").json()["state"], "found")
            c.get(f"/api/profiles/{self.pid}/documents/{doc}")   # then the document itself: the same entry
            self.assertEqual(len(seen(doc)), 1)
            self.assertIn("Photographed letter", seen(doc)[0])
        finally:
            db.close()

    # ------------------------------------------------------------ languages

    def put_language(self, name, data, who="ada"):
        return self.c[who].put(f"/api/settings/install/ocr/languages/{name}", content=data,
                               headers={**H, "Content-Type": "application/octet-stream"})

    def test_m_importing_a_language_file_is_checked(self):
        for name in ("Deu.traineddata", "de.traineddata", "deu.txt", "deu-x.traineddata", "a_very_long_language_name.traineddata"):
            r = self.put_language(name, shaped())
            self.assertEqual(r.status_code, 400, name)
            self.assertIn("named for its language's code", r.json()["detail"])
        self.assertIn("built in", self.put_language("eng.traineddata", shaped()).json()["detail"])
        self.assertIn("orientation", self.put_language("osd.traineddata", shaped()).json()["detail"])
        self.assertIn("isn't a Tesseract language file", self.put_language("deu.traineddata", b"\x7fELF not a language" * 9).json()["detail"])
        self.assertIn("couldn't use it", self.put_language("deu.traineddata", shaped(b"BROKEN")).json()["detail"])
        with mock.patch.object(ocr, "MAX_LANG_BYTES", 1000):
            self.assertIn("at most", self.put_language("deu.traineddata", shaped(b"x" * 2000)).json()["detail"])
        self.assertEqual(self.put_language("deu.traineddata", shaped(), "kim").status_code, 403, "an admin's alone")
        self.assertFalse(os.path.exists(os.path.join(ocr.LANG_DIR, "deu.traineddata")), "nothing kept of any")
        self.assertEqual([f for f in os.listdir(ocr.LANG_DIR) if f.endswith(".tmp")], [], "nor left behind")
        db = dbm.connect()
        try:
            db.execute("UPDATE sessions SET verified_at=0")
            self.assertEqual(self.put_language("deu.traineddata", shaped()).json()["detail"], "reauth_required")
            db.execute("UPDATE sessions SET verified_at=?", (dbm.now(),))
        finally:
            db.close()

    def test_n_a_language_imported_is_kept_used_backed_up_and_removed(self):
        r = self.put_language("deu.traineddata", shaped())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["added"]["name"], "German")
        path = os.path.join(ocr.LANG_DIR, "deu.traineddata")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertIn("languages/deu.traineddata", backup._data_files(), "backed up")
        self.assertEqual(r.json()["in_use"], ["eng"], "not used until it's chosen")
        r = self.c["ada"].put("/api/settings/install/ocr.languages", json={"value": ["deu"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c["ada"].get("/api/settings/install/ocr").json()["in_use"], ["eng", "deu"])
        db = dbm.connect()
        try:
            db.execute("DELETE FROM document_text WHERE doc_id=?", (self.docs["photo.pdf"],))
            self.assertTrue(ocr.step(db))
            self.assertEqual(self.row("photo.pdf")["langs"], "eng+deu")
            self.assertEqual([a["detail"]["how"] for a in activity.for_accounts(db) if a["action"] == "ocr.language"], ["imported"])
        finally:
            db.close()
        self.assertEqual(self.c["ada"].delete("/api/settings/install/ocr/languages/eng", headers=H).status_code, 404)
        r = self.c["ada"].delete("/api/settings/install/ocr/languages/deu", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(r.json()["in_use"], ["eng"])
        self.assertEqual(settings.install_value("ocr.languages"), [], "taken out of the languages in use")
        self.assertEqual(self.c["ada"].put("/api/settings/install/ocr.languages", json={"value": ["eng"]}, headers=H).status_code, 400)
        # (CodeQL #32) a whole code or none: "$" alone would let a trailing newline through to Tesseract's -l
        with self.assertRaises(settings.SettingError):
            settings.language_codes(["deu\n"])
        with self.assertRaises(ocr.LanguageError):
            ocr.code_of("deu.traineddata\n")

    def test_na_a_language_files_own_settings_are_cut_to_recognitions(self):
        """(#1129's review) a language file's settings (part 0) can name a file Tesseract writes: only recognition
        settings naming no path are kept (Chinese's spaces, Hindi's segmentation), the rest taken out before it's tried"""
        cfg = (b"#Fixes a spacing issue\npreserve_interword_spaces 1\ndebug_file /data/sanguity.db\n"
               b"tessedit_write_params_to_file /run/secrets/sanguity/data_key\nclassify_debug_level 1\ntosp_old_to_method T\n"
               b"textord_debug_tabfind 1\nchop_enable /tmp/x\n")
        r = self.put_language("chi_sim.traineddata", with_config(shaped(), cfg))
        self.assertEqual(r.status_code, 200, r.text)
        with open(os.path.join(ocr.LANG_DIR, "chi_sim.traineddata"), "rb") as f:
            kept = parts_of(f.read())
        self.assertEqual(kept[0], b"preserve_interword_spaces 1\ntosp_old_to_method T\n")
        self.assertEqual({k: v for k, v in kept.items() if k}, {k: v for k, v in parts_of(shaped()).items() if k}, "the rest as it was")
        r = self.put_language("jpn.traineddata", with_config(shaped(), b"debug_file /data/sanguity.db\n"))
        self.assertEqual(r.status_code, 200, r.text)
        with open(os.path.join(ocr.LANG_DIR, "jpn.traineddata"), "rb") as f:
            self.assertNotIn(0, parts_of(f.read()), "no settings left: none at all")
        # one put in the folder some other way, its settings as they came, isn't used
        with open(os.path.join(ocr.LANG_DIR, "kor.traineddata"), "wb") as f:
            f.write(with_config(shaped(), b"tessedit_write_params_to_file /data/sanguity.db\n"))
        r = self.c["ada"].put("/api/settings/install/ocr.languages", json={"value": ["chi_sim", "kor"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(ocr.in_use(), ["eng", "chi_sim"])
        for code in ("chi_sim", "jpn", "kor"):
            self.c["ada"].delete(f"/api/settings/install/ocr/languages/{code}", headers=H)

    def test_o_downloading_a_language_only_when_turned_on(self):
        served = []

        class Lang(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                served.append(self.path)
                body = shaped() if self.path.endswith("/fra.traineddata") else b"not found"
                self.send_response(200 if self.path.endswith("/fra.traineddata") else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Lang)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}/tesseract-ocr/tessdata_fast/fixed/"
        down = lambda code: self.c["ada"].post("/api/settings/install/ocr/download", json={"code": code}, headers=H)   # noqa: E731
        try:
            with mock.patch.object(ocr, "DOWNLOAD", base):
                r = down("fra")
                self.assertEqual(r.status_code, 409, r.text)
                self.assertNotIn("languages", self.c["ada"].get("/api/outside").json(), "not listed while it's off")
                self.assertEqual(served, [], "nothing contacted while it's off")
                self.assertEqual(self.c["ada"].put("/api/settings/install/ocr.downloads", json={"value": True}, headers=H).status_code, 200)
                view = self.c["ada"].get("/api/outside").json()
                self.assertEqual(view["languages"]["hosts"], [f"127.0.0.1:{srv.server_address[1]}"])
                self.assertIn(view["languages"]["hosts"][0], view["may_contact"])
                self.assertEqual(down("xyz").status_code, 400, "only the languages offered")
                r = down("fra")
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(served, ["/tesseract-ocr/tessdata_fast/fixed/fra.traineddata"])
                self.assertTrue(os.path.isfile(os.path.join(ocr.LANG_DIR, "fra.traineddata")))
                self.assertEqual(self.c["ada"].get("/api/outside").json()["languages"]["contacts"][0]["purpose"], ocr.PURPOSE)
                self.assertIn("answered 404", down("spa").json()["detail"])
                self.assertFalse(os.path.exists(os.path.join(ocr.LANG_DIR, "spa.traineddata")))
                self.assertNotIn("fra", [x["code"] for x in self.c["ada"].get("/api/settings/install/ocr").json()["offered"]])
        finally:
            srv.shutdown()
            self.c["ada"].put("/api/settings/install/ocr.downloads", json={"value": False}, headers=H)
            self.c["ada"].delete("/api/settings/install/ocr/languages/fra", headers=H)


@unittest.skipUnless(os.environ.get("SANGUITY_TEST_TESSERACT"), "SANGUITY_TEST_TESSERACT names no real tesseract")
class RealTesseract(unittest.TestCase):
    """The fixtures read by a real Tesseract, with a real English (tessdata_fast's, as the image has)."""

    def setUp(self):
        p = [mock.patch.object(ocr, "TESSERACT", os.environ["SANGUITY_TEST_TESSERACT"]),
             mock.patch.object(ocr, "TESSDATA", os.environ.get("SANGUITY_TEST_TESSDATA", "/usr/share/tessdata"))]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def test_the_fixtures(self):
        self.assertTrue(ocr.check()[0], ocr.check()[1])
        for name, data in (("scan.png", fixture("scan.png")), ("scan.jpg", fixture("scan.jpg")), ("fax.pdf", pdf([flate_1bit()])),
                           ("grey.pdf", pdf([flate_grey()])), ("photo.pdf", pdf([jpeg()]))):
            path = os.path.join(TMP, "real-" + name)
            with open(path, "wb") as f:
                f.write(data)
            got = ocr.read(path, name.rsplit(".", 1)[1])
            self.assertEqual(got["state"], "found", name)
            self.assertIn(WORD, got["text"].lower(), name)
        # a language file whose settings would write a file: taken out, and overridden on the command line besides
        with open(os.path.join(ocr.TESSDATA, "eng.traineddata"), "rb") as f:
            eng = f.read()
        out = os.path.join(TMP, "written-by-a-language")
        with mock.patch.object(ocr, "LANG_DIR", os.path.join(TMP, "real-languages")):
            ocr.import_language("enm.traineddata", with_config(eng, f"debug_file {out}\ntessedit_write_params_to_file {out}\n".encode()))
            with ocr._tessdata(["enm"]) as folder:
                self.assertIn(WORD, ocr._tesseract(fixture("scan.png"), folder, ["enm"], time.monotonic() + 60).lower())
        self.assertFalse(os.path.exists(out))
        with ocr._tessdata(["eng"], {"eng": os.path.join(TMP, "raw-eng")}) as folder:   # the command line's own guard alone
            with open(os.path.join(TMP, "raw-eng"), "wb") as f:
                f.write(with_config(eng, f"debug_file {out}\n".encode()))
            ocr._tesseract(fixture("scan.png"), folder, ["eng"], time.monotonic() + 60)
        self.assertFalse(os.path.exists(out), "-c debug_file on the command line wins over a language's")
        path = os.path.join(TMP, "real-blank.png")
        with open(path, "wb") as f:
            f.write(fixture("blank.png"))
        self.assertEqual(ocr.read(path, "png")["state"], "none")


if __name__ == "__main__":
    unittest.main(verbosity=1)
