#!/usr/bin/env python3
"""Scans in the phone app: pages kept as one document (server/phone_add.py scan), and the words of scans, photos and PDFs read in
the background (server/phone_words.py, server/ocr.py read_handed).

- A scan is one PDF of its pages and one import, titled and dated as given, found by a word on any page, undone whole. When it
  can't be saved nothing of it is kept but the pages, which go once it's saved, given up, or at the next start.
- Words: a PDF's own, else those the phone's code reads off its pages; none; a reader that keeps dying costs one document only,
  after time to get over it; a fault of the phone's costs none.
- An import, a page to look at, the app leaving the screen and its end each have what's being read ended at once, and none of
  them is counted as a try. A long document then goes on at the page it was at, and holds no other up; its pages in memory go
  with it.
- What the reader says is checked: nothing a server's own reading wouldn't say is kept.

The phone's own code is stood in for. Fictional data only.

  python3 tests/test_phone_words.py
"""
import contextlib, datetime, errno, io, itertools, json, logging, os, sqlite3, struct, tempfile, threading, time, unittest
from unittest import mock

import test_phone_mode as mode   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import ROOT, TMP, inside

from server import clock, crypto, db as dbm, doc_add, doccat, handed, journal_photos, ocr, pdfdoc, phone, phone_add, phone_backup, phone_words, reader, records, sandbox   # noqa: E402

PLAIN = os.path.join(TMP, "temporary")
SCANNED = os.path.join(PLAIN, "scan")
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.jpg"), "rb") as f:
    JPEG = f.read()
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as f:
    PNG = f.read()
SCRAP = crypto.FIELD + "A" * 56   # looks sealed, and opens with no key
FULL = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def setUpModule():
    os.makedirs(PLAIN)
    tempfile.tempdir = PLAIN
    logging.getLogger("sanguity").setLevel(logging.CRITICAL)   # failures are expected here
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()
    tempfile.tempdir = None


def page(n):
    """A JPEG of a page n pixels wide, as its header has it: which page it is, to whatever reads it here."""
    i = 2
    while JPEG[i + 1] != 0xC0:
        i += 2 + int.from_bytes(JPEG[i + 2:i + 4], "big")
    return JPEG[:i + 7] + struct.pack(">H", n) + JPEG[i + 9:]


def leave(*pages):
    os.makedirs(SCANNED, exist_ok=True)
    for n, raw in enumerate(pages):
        with open(os.path.join(SCANNED, str(n)), "wb") as f:
            f.write(raw)


def new_profile():
    return inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]


def scan(pid, title=None, day=None, pages=None):
    """The scan saved, said to have so many pages (None: as many as were left)."""
    if pages is None:
        pages = len(os.listdir(SCANNED)) if os.path.isdir(SCANNED) else 1
    return inside("POST", f"/api/profiles/{pid}/phone/scan", {"pages": pages or 1, "title": title, "day": day})


def listed(pid, q=""):
    return inside("GET", f"/api/profiles/{pid}/phone/documents?q={q}").json()["rows"]


def said(pid):
    return inside("GET", f"/api/profiles/{pid}/phone/words").json()["said"]


def rows(sql, *args):
    db = dbm.connect()
    try:
        return [dict(r) for r in db.execute(sql, args).fetchall()]
    finally:
        db.close()


def text(doc):
    """What's kept of a document's words, its body opened."""
    r = rows("SELECT * FROM document_text WHERE doc_id=?", doc)
    return r and {**r[0], "body": crypto.dec(r[0]["body"])}


def state(doc):
    return (text(doc) or {}).get("state")


def kept(pid):
    """What there is of a profile's documents: rows and sealed files."""
    base = os.path.join(TMP, "profiles", str(pid))
    n = {t: rows(f"SELECT COUNT(*) AS n FROM {t} WHERE profile_id=?", pid)[0]["n"] for t in ("documents", "imports", "events", "edits", "doc_catalog")}
    return {**n, "files": sum(len(names) for _, _, names in os.walk(base)), "notes": rows("SELECT k FROM meta WHERE k LIKE 'phone_adding:%'")}


NOTHING = {"documents": 0, "imports": 0, "events": 0, "edits": 0, "doc_catalog": 0, "files": 0, "notes": []}


def idle():
    """Nothing is being read, and what came of the last is noted."""
    return sandbox._reading is None and phone_words._reads is None


def judged():
    """And if its reader died, it's known whether that was the phone."""
    return idle() and not phone_words._unsure


def until(ask, what="it never came", seconds=20):
    end = time.monotonic() + seconds
    while not (got := ask()):
        if time.monotonic() > end:
            raise AssertionError(what)
        time.sleep(0.01)
    return got


@contextlib.contextmanager
def reading(words, picture_of=None, start=reader.in_thread, own=lambda: ""):
    """The app's reader with this as the phone's own code, and the words' thread going on. own: what's read on the app's own page."""
    ocr.words = words and (lambda picture: own() if (picture.width, picture.height) == phone_words.OWN else words(picture))
    ocr.picture_of, sandbox.reader = picture_of, start
    phone_words.go_on()
    try:
        yield
    finally:
        phone_words.pause()
        until(idle)
        ocr.words = ocr.picture_of = sandbox.reader = None


def brought(pid, files):
    """Documents added as a file of each: {title: id}."""
    db = dbm.connect()
    try:
        who = db.execute("SELECT * FROM users WHERE id=?", (phone.person_id(db),)).fetchone()
        out = {}
        for name, raw in files.items():
            with contextlib.ExitStack() as stack:
                if sandbox.reader is None:
                    sandbox.reader = reader.in_thread
                    stack.callback(setattr, sandbox, "reader", None)
                up = phone_add.uploads.create(db, pid, who["id"])
                phone_add.uploads.add_file(db, pid, up, name, io.BytesIO(raw))
                phone_add.uploads.finish(db, pid, up)
                got = doc_add.add(db, pid, who, up, [name])["added"][0]
                out[got["title"]] = got["doc"]
        return out
    finally:
        db.close()


def layered(*texts):
    doc = pdfdoc.Document(title="Made up")
    for t in texts:
        doc.page().text(50, 740, t, size=12)
    return doc.output()


def by_width(said):
    """The phone's words: said by how wide the picture is."""
    return lambda picture: said.get(picture.width, "")


@contextlib.contextmanager
def ended():
    """The app ended, and opened again by its own start (main.lifespan); in between, what the database is made to hold."""
    mode.client.__exit__(None, None, None)
    db = dbm.connect()
    try:
        yield db
    finally:
        db.close()
        mode.client.__enter__()
        phone_words.pause()


class Forgetful(unittest.TestCase):
    """Each test's documents gone after it: the next test's are the only ones to read."""
    def tearDown(self):
        phone_words.stop()
        phone_words.start()
        phone_words.pause()
        db = dbm.connect()
        db.execute("DELETE FROM documents")
        db.close()
        phone_add._remove(SCANNED)


class Scan(Forgetful):
    def test_three_pages_are_one_document(self):
        pid = new_profile()
        leave(page(301), journal_photos.strip(page(302))[0], page(303))
        r = scan(pid, "Results 5/3, Dr. Ana Pérez", "2026-03-05")
        self.assertEqual(r.status_code, 201, r.body)
        got = r.json()
        self.assertEqual((set(got), got["title"]), ({"doc", "title", "import"}, "Results 5/3, Dr. Ana Pérez"))
        self.assertFalse(os.path.exists(SCANNED))
        self.assertEqual([(x["id"], x["title"], x["day"]) for x in listed(pid)], [(got["doc"], got["title"], "2026-03-05")])
        self.assertEqual(kept(pid)["notes"], [])
        with reading(by_width({301: "the first page", 302: "zinnwaldite was found here", 303: "the last page"})):
            until(lambda: state(got["doc"]) == "found")
        self.assertEqual({k: text(got["doc"])[k] for k in ("source", "pages", "read", "capped", "body")},
                         {"source": "ocr", "pages": 3, "read": 3, "capped": None, "body": "the first page\n\nzinnwaldite was found here\n\nthe last page"})
        self.assertEqual([x["id"] for x in listed(pid, "zinnwaldite")], [got["doc"]])
        self.assertEqual(rows("SELECT COUNT(*) AS n FROM results WHERE profile_id=?", pid), [{"n": 0}])   # nothing read is a record
        r = inside("POST", f"/api/profiles/{pid}/imports/{got['import']}/undo")
        self.assertEqual(r.status_code, 200, r.body)
        self.assertEqual((kept(pid), listed(pid), text(got["doc"])), (NOTHING, [], []))

    def test_what_its_called(self):
        pid = new_profile()
        for n, (title, want) in enumerate(((None, "Scanned page"), ("  ", "Scanned page"), ("x" * 200, "x" * 200), (".pdf", "Scanned page"),
                                             ("\u200b\u202e\u3164\ufe0f", "Scanned page"), ("Document", "Document"), ("検査 5/3", "検査 5/3"))):
            leave(page(310 + n))
            self.assertEqual(scan(pid, title).json()["title"], want)
        leave(page(320), page(321), page(322))
        self.assertEqual(scan(pid, day=(clock.today() + datetime.timedelta(1)).isoformat()).json()["title"], "Scan of 3 pages")
        self.assertEqual({x["day"] for x in listed(pid) if x["title"] != "Scan of 3 pages"}, {clock.today().isoformat()})

    def test_what_cant_be_saved_leaves_only_the_pages(self):
        pid = new_profile()
        png = "Pages for one document must be photos (JPEG). Add PNGs as documents of their own."
        for pages, status, words in (([page(1), b"not a picture"], 400, "Page 2 isn't a PDF, a JPEG photo or a PNG picture, so it can't be added as a document."),
                                     ([page(1), PNG], 400, png), ([page(1), b""], 400, "Page 2 is empty: there's nothing in it to read."),
                                     ([page(1), page(2), page(1)], 400, "Page 3 is the same file as Page 1."),
                                     ([page(n + 1) for n in range(101)], 400, "One document can have at most 100 pages.")):
            with self.subTest(words):
                leave(*pages)
                r = scan(pid)
                self.assertEqual((r.status_code, r.json()["detail"]), (status, words))
                self.assertEqual(sorted(os.listdir(SCANNED), key=int), [str(n) for n in range(len(pages))])
                self.assertEqual(kept(pid), NOTHING)
                self.assertEqual(inside("POST", "/api/phone/scan/done", {}).json(), {})   # given up
                self.assertFalse(os.path.exists(SCANNED))
        r = scan(pid)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, phone_add.NO_PAGES_SAID))
        os.makedirs(SCANNED)
        self.assertEqual(scan(pid).json()["detail"], phone_add.NO_PAGES_SAID)

    def test_beside_another_documents_damaged_path(self):
        """The upload is the scan's own, so whether another document is kept in it isn't asked."""
        pid = new_profile()
        leave(page(1))
        first = scan(pid, "The first").json()["doc"]
        db = dbm.connect()
        db.execute("UPDATE documents SET path=? WHERE id=?", (SCRAP, first))
        db.close()
        leave(page(2), page(3))
        r = scan(pid, "The second")
        self.assertEqual((r.status_code, r.json().get("title")), (201, "The second"), r.body)
        self.assertEqual({x["title"] for x in listed(pid)}, {"The first", "The second"})

    def test_beside_a_damaged_record(self):
        """Refused in words of its own; nothing is left but the pages, which can be saved once the record can be read."""
        pid = new_profile()
        leave(page(1))
        self.assertEqual(scan(pid, "The first").status_code, 201)
        body = rows("SELECT body FROM events WHERE profile_id=?", pid)[0]["body"]

        def put(value):
            db = dbm.connect()
            db.execute("UPDATE events SET body=? WHERE profile_id=?", (value, pid))
            db.close()
            records.forget(pid)
        put(SCRAP)
        was, pages = kept(pid), [page(2), page(3)]
        leave(*pages)
        r = scan(pid, "The second")
        self.assertEqual((r.status_code, r.json()), (409, {"damaged": True, "detail": "Some of Rosalind Fictional's records can't be read, so these pages weren't saved. "
                                                                                      "Save what can be read, or bring back a backup."}))
        self.assertEqual(kept(pid), was)
        left = []
        for n in sorted(os.listdir(SCANNED)):
            with open(os.path.join(SCANNED, n), "rb") as f:
                left.append(f.read())
        self.assertEqual(left, pages)
        put(body)
        self.assertEqual(scan(pid, "The second").status_code, 201)
        self.assertFalse(os.path.exists(SCANNED))

    def test_what_was_sent(self):
        pid = new_profile()
        leave(page(1))
        for body, words in (({"day": "05/03/2026"}, phone_add.DAY_SAID), ({"day": "2026-02-30"}, phone_add.DAY_SAID), ({"day": 5}, phone_add.DAY_SAID),
                            ({"day": "0001-01-01"}, phone_add.DAY_SAID), ({"day": (clock.today() + datetime.timedelta(2)).isoformat()}, phone_add.AHEAD_SAID),
                            *(({"pages": n}, phone_add.COUNT_SAID) for n in (None, 0, -1, "1", True, 1.0)), ({"title": "x" * 201}, "A title is at most 200 characters."),
                            ({"title": ["x"]}, "A title is at most 200 characters.")):
            r = inside("POST", f"/api/profiles/{pid}/phone/scan", {"pages": 1, **body})
            self.assertEqual((r.status_code, r.json()["detail"], kept(pid)), (400, words, NOTHING), body)
        self.assertEqual(scan(pid + 1000).status_code, 404)
        self.assertEqual(os.listdir(SCANNED), ["0"])

    def test_another_scans_pages(self):
        """Three pages that couldn't be saved, then a scan of one written over them: never the two that are left with it."""
        pid, other = new_profile(), new_profile()
        leave(page(1), page(2), b"")
        self.assertEqual(scan(pid).status_code, 400)
        leave(page(4))
        for n in (1, 2, 4):
            r = scan(other, pages=n)
            self.assertEqual((r.status_code, r.json()["detail"], kept(other)), (409, phone_add.OTHER_PAGES_SAID, NOTHING))
        self.assertEqual(len(os.listdir(SCANNED)), 3)

    def test_a_stop_in_the_middle(self):
        """Whenever the phone ends the app, the next start has nothing of the scan left, sealed or not."""
        class Ended(BaseException):
            pass
        pid = new_profile()
        for where in ((phone_add.uploads, "finish"), (doc_add, "_store"), (doc_add.uploads, "ready_in")):
            leave(page(1))
            with self.subTest(where[1]), mock.patch.object(*where, side_effect=Ended), mock.patch.object(phone_add.uploads, "discard"), \
                    mock.patch.object(phone_add, "unnoted"), mock.patch.object(phone_add, "_drop"):   # weakened: an app that's ended clears up nothing
                db = dbm.connect()
                try:
                    with self.assertRaises(Ended):
                        phone_add.scan(db, pid, db.execute("SELECT * FROM users WHERE id=?", (phone.person_id(db),)).fetchone(), 1)
                finally:
                    db.close()
            self.assertGreater(kept(pid)["files"], 0)
            phone_add.clear()
            db = dbm.connect()
            phone_add.sweep(db)
            db.close()
            self.assertEqual((kept(pid), os.path.exists(SCANNED)), (NOTHING, False))

    def test_undone_with_what_was_corrected(self):
        pid = new_profile()
        leave(page(1))
        got = scan(pid, "One").json()
        leave(page(2))
        other = scan(pid, "Two").json()
        event = rows("SELECT id FROM events WHERE import_id=?", got["import"])[0]["id"]
        for change in ({"action": "rename", "title": "Letter about the knee"}, {"action": "date", "t": "2025-01-02"}):
            r = inside("POST", f"/api/profiles/{pid}/edits", {"event": event, **change})
            self.assertEqual(r.status_code, 201, r.body)
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                doccat.link_or_show(db, pid, doccat.row_key(db, pid, other["doc"]), {"type": "event", "key": doccat.row_key(db, pid, got["doc"])}, None, False)
        finally:
            db.close()
        links = "SELECT COUNT(*) AS n FROM doc_links WHERE profile_id=?"
        self.assertEqual((kept(pid)["edits"], rows(links, pid)), (2, [{"n": 1}]))
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{got['import']}/undo").status_code, 200)
        self.assertEqual((kept(pid)["edits"], kept(pid)["doc_catalog"], rows(links, pid)), (0, 1, [{"n": 0}]))
        self.assertEqual([x["id"] for x in listed(pid)], [other["doc"]])

    def test_only_plain_pages(self):
        """No link is followed, and a page that isn't there isn't passed over in silence."""
        pid, other = new_profile(), os.path.join(TMP, "someone-elses")
        with open(other, "wb") as f:
            f.write(page(9))
        for make in (lambda: os.symlink(other, os.path.join(SCANNED, "1")), lambda: os.mkdir(os.path.join(SCANNED, "1")),
                     lambda: os.rename(os.path.join(SCANNED, "0"), os.path.join(SCANNED, "1")), lambda: open(os.path.join(SCANNED, "1.part"), "w").close()):
            leave(page(1))
            make()
            r = scan(pid)
            self.assertEqual((r.status_code, r.json()["detail"], kept(pid)), (400, phone_add.PAGES_SAID, NOTHING))
            phone_add.scan_done()
        os.symlink(TMP, SCANNED)
        self.assertEqual(scan(pid).json()["detail"], phone_add.PAGES_SAID)
        phone_add.scan_done()
        self.assertTrue(os.path.exists(other))

    def test_a_full_phone(self):
        """Whatever finds it full: nothing of the scan is kept but its pages, and it's saved once there's room."""
        pid = new_profile()
        for where in ((phone_add, "_free", {"return_value": 10}), (phone_add.uploads, "add_file", {"side_effect": FULL}), (doc_add, "_store", {"side_effect": FULL}),
                      (doc_add.uploads, "take_out", {"side_effect": FULL})):
            leave(page(1), page(2))
            with self.subTest(where[1]), mock.patch.object(*where[:2], **where[2]):   # weakened: a disk can't be filled up here
                r = scan(pid)
                self.assertEqual((r.status_code, r.json()["detail"], kept(pid)), (507, phone_add.SCAN_FULL_SAID, NOTHING))
                self.assertEqual(sorted(os.listdir(SCANNED)), ["0", "1"])
        self.assertEqual(scan(pid).status_code, 201)
        self.assertFalse(os.path.exists(SCANNED))

    def test_the_next_start_clears_them(self):
        leave(page(1))
        phone_add.clear()
        self.assertFalse(os.path.exists(SCANNED))

    def test_the_same_scan_again(self):
        pid = new_profile()
        leave(page(1))
        self.assertEqual(scan(pid, "One").status_code, 201)
        leave(page(1))
        r = scan(pid, "Two")
        self.assertEqual((r.status_code, r.json()["detail"], len(listed(pid))), (409, "This scan is here already, so it wasn't saved again.", 1))


class Words(Forgetful):
    def test_each_kind_of_document(self):
        """A PDF's own words; else its JPEG as it is, turned as the page is, or the page drawn; a photo, turned as its camera noted."""
        pid, seen = new_profile(), []
        photo = page(401)
        photo = photo[:2] + journal_photos._orientation_exif(6) + photo[2:]
        docs = brought(pid, {"Letter.pdf": layered("Your appointment is on the second floor of the building"), "Scan.pdf": pdfdoc.from_jpegs([(page(402), 270)]),
                             "Photo.jpg": photo, "Picture.png": PNG})

        def words(picture):
            seen.append((picture.kind, picture.width, picture.turn))
            return "" if picture.kind == "png" else f"words of picture {picture.width}\x00\x0cand more"
        with reading(words):
            until(lambda: said(pid) is None)
        self.assertEqual({t: (text(d)["state"], text(d)["source"], text(d)["body"]) for t, d in docs.items()}, {
            "Letter": ("found", "layer", "Your appointment is on the second floor of the building"),
            "Scan": ("found", "ocr", "words of picture 402 \nand more"), "Photo": ("found", "ocr", "words of picture 401 \nand more"), "Picture": ("none", None, None)})
        self.assertEqual(seen, [("png", ocr.dimensions(PNG)[0][0], 0), ("jpg", 401, 90), ("jpg", 402, 270)])   # the newest first
        got = inside("GET", f"/api/profiles/{pid}/phone/documents/{docs['Picture']}").json()
        self.assertEqual(got["words_said"], "No words could be read in this scan, so search finds it by its title and details only.")

    def read(self, raw, ext, words, picture_of=None, seconds=ocr.MAX_SECONDS):
        its = phone_words._Partly("a document", 1)
        its.began = time.monotonic()
        with tempfile.TemporaryFile() as f, mock.patch.multiple(ocr, words=words, picture_of=picture_of):   # weakened: the two the phone app sets
            f.write(raw)
            f.flush()
            its.last = phone_words._ended(ocr.read_handed(its.page, handed.Handed(f.fileno(), 0, len(raw), f"document.{ext}"), ext, seconds=seconds))
            return its.answer()

    def test_drawn_where_the_picture_itself_wont_do(self):
        def refuses_jpeg(picture):
            if picture.kind != "png":
                raise ValueError("a kind of JPEG it doesn't read")
            return "words of the drawn page"
        drawn = []

        def picture_of(file, n, width):
            drawn.append((n, width))
            return PNG
        found = {"state": "found", "source": "ocr", "text": "words of the drawn page"}
        self.assertEqual(self.read(pdfdoc.from_jpegs([(JPEG, 0)]), "pdf", refuses_jpeg, picture_of), {**found, "pages": 1, "read": 1, "capped": None})
        gif = b"GIF89a" + struct.pack("<HHBBB", 30, 20, 0, 0, 0) + b"," + struct.pack("<HHHHB", 0, 0, 30, 20, 0) + b"\x02\x01\x00\x00;"
        self.assertEqual(self.read(gif, "gif", refuses_jpeg, picture_of)["text"], found["text"])
        self.assertEqual(drawn[1], (0, 30))
        self.assertEqual(self.read(gif, "gif", refuses_jpeg), {"state": "failed", "why": "unreadable"})   # no words, no picture
        self.assertEqual(self.read(b"nothing", "png", refuses_jpeg), {"state": "failed", "why": "unreadable"})
        self.assertEqual(self.read(b"nothing", "pdf", refuses_jpeg), {"state": "failed", "why": "unreadable"})
        self.assertEqual(self.read(layered("Too few", ""), "pdf", None), {"state": "none", "pages": 2, "read": 2, "capped": None})
        with self.assertRaises(phone_words._PassedOver):
            self.read(JPEG, "jpg", None)

    def test_a_long_one_is_read_as_far_as_a_scan_may_go(self):
        self.assertEqual(ocr.MAX_PAGES, doc_add.MAX_PAGES)
        long = pdfdoc.from_jpegs([(page(100 + n), 0) for n in range(ocr.MAX_PAGES + 2)])
        got = self.read(long, "pdf", lambda p: f"page number {p.width}")
        self.assertEqual((got["pages"], got["read"], got["capped"]), (ocr.MAX_PAGES + 2, ocr.MAX_PAGES, "pages"))
        self.assertEqual(self.read(long, "pdf", lambda p: "never", seconds=0)["capped"], "time")

    def test_pages_whose_words_couldnt_be_read(self):
        """Said on the document's page and its row, and not of pages that have none on them."""
        pid, sure = new_profile(), "These words are fine"

        def words(picture):
            if picture.width in (611, 621, 651):
                raise ValueError("it can't be read")
            if picture.width in (614, 641):   # as if it took the phone's time for a page: what there was by then is kept
                time.sleep(ocr.WORDS_SECONDS)
            return "" if picture.width in (612, 622, 631, 632) else sure
        pdf = lambda *at: pdfdoc.from_jpegs([(page(n), 0) for n in at])   # noqa: E731
        with mock.patch.object(ocr, "WORDS_SECONDS", 0.3):   # weakened: nobody waits a minute for a page here
            docs = brought(pid, {"Two of five.pdf": pdf(610, 611, 612, 613, 614), "One of two, no words.pdf": pdf(621, 622), "Wounds.pdf": pdf(631, 632), "Wound.jpg": page(631),
                                 "Slow.jpg": page(641), "Lost.jpg": page(651), "Lost alone.pdf": pdf(651), "Fine.pdf": pdf(660, 661)})
            with reading(words):
                until(lambda: said(pid) is None and idle())
        under = {r["title"]: r["under"].partition(", ")[2] for r in listed(pid)}
        none = "No words could be read in this scan, so search finds it by its title and details only."
        lost = "The words in this document couldn't be read, so search finds it by its title and details only."
        for title, row, its in (("Two of five", "5 pages, not all the words of 2 could be read", "Not all the words of 2 of 5 pages could be read, so the search may not find them."),
                                ("One of two, no words", "2 pages, not all the words of 1 could be read", "Not all the words of 1 of 2 pages could be read, so the search may not find them."),
                                ("Wounds", "2 pages", none), ("Wound", "", none), ("Fine", "2 pages", None), ("Lost", "its words couldn't be read", lost),
                                ("Lost alone", "1 page, its words couldn't be read", lost),
                                ("Slow", "not all its words could be read", "Not all the words on this page could be read, so the search may not find it by them.")):
            with self.subTest(title):
                self.assertEqual((under[title], inside("GET", f"/api/profiles/{pid}/phone/documents/{docs[title]}").json()["words_said"]), (row, its))
        self.assertEqual({r["title"] for r in listed(pid, "fine")}, {"Two of five", "Slow", "Fine"})
        self.assertEqual(text(docs["Two of five"])["body"].count(sure), 3)

    def test_first_pages_of_which_some_couldnt_be_read(self):
        pid = new_profile()
        doc = brought(pid, {"Long.pdf": pdfdoc.from_jpegs([(page(700 + n), 0) for n in range(4)])})["Long"]

        def words(picture):
            if picture.width == 701:
                raise ValueError("it can't be read")
            return "these words are fine"
        with mock.patch.object(ocr, "MAX_PAGES", 3), reading(words):   # weakened: a hundred pages take a while
            until(lambda: state(doc) == "found")
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/documents/{doc}").json()["words_said"],
                         "Only the words on its first 3 pages were read, so search doesn't find it by what's on the others. Not all the words of 1 of those could be read.")

    def test_what_is_said_of_a_long_one(self):
        """Of more than a hundred pages: those that weren't tried too, with words found or without, and with how many there are known or not (a TIFF's)."""
        pid = new_profile()
        doc = brought(pid, {"Long.pdf": pdfdoc.from_jpegs([(page(700), 0)])})["Long"]
        lost = "The words in this document couldn't be read, so search finds it by its title and details only."
        first = "Only the words on its first 100 pages were read, so search doesn't find it by what's on the others."
        none = "No words were found on its first 100 pages, and the others weren't read, so search finds it by its title and details only."
        some = "Not all the words of 2 of those could be read."
        for state_, pages, unread, row, its in (
                ("found", 150, 0, "", first), ("found", 150, 2, "not all the words of 2 could be read", f"{first} {some}"), ("none", 150, 0, "", none),
                ("none", 150, 2, "not all the words of 2 could be read", f"{none} {some}"), ("none", 150, 100, "its words couldn't be read", lost),
                ("found", None, 2, "not all the words of 2 could be read", f"{first} {some}"), ("none", None, 1, "not all the words of 1 could be read", none + " Not all the words of 1 of those could be read."),
                ("none", None, 100, "its words couldn't be read", lost), ("found", 100, 0, "", None),
                ("found", 100, 100, "not all the words of 100 could be read", "Not all the words of 100 of 100 pages could be read, so the search may not find them.")):
            with self.subTest(state=state_, pages=pages, unread=unread):
                db = dbm.connect()
                db.execute("INSERT OR REPLACE INTO document_text(doc_id, state, tries, at, pages, read, why, body) VALUES(?, ?, 1, ?, ?, 100, ?, ?)",
                           (doc, state_, dbm.now(), pages, f"unread:{unread}" if unread else None, crypto.enc("two words") if state_ == "found" else None))
                db.close()
                under = listed(pid)[0]["under"].partition(", ")[2]
                self.assertEqual((under, inside("GET", f"/api/profiles/{pid}/phone/documents/{doc}").json()["words_said"]),
                                 (", ".join(x for x in (f"{pages} pages" if pages else "", row) if x), its))

    def test_a_page_whose_own_text_cant_be_taken_out(self):
        with mock.patch("pypdf.PageObject.extract_text", side_effect=KeyError("made up")):   # weakened: no made-up PDF opens and does this in every version of pypdf
            got = self.read(layered("Your appointment is on the second floor of the building", ""), "pdf", None)
        self.assertEqual(got, {"state": "none", "pages": 2, "read": 2, "capped": None, "why": "unread:2"})

    def test_a_minute_at_a_time(self):
        """One the app ended with: read once it's been open for a little at its next opening, whatever was read since. One that ends it
        each time is tried three times, and then it's done with."""
        pid, asked = new_profile(), []
        docs = brought(pid, {"Deadly.jpg": page(502), "Scan.jpg": page(503)})

        def words(picture):
            asked.append(picture.width)
            if picture.width == 502:
                raise RuntimeError("as if it died")
            return "these words are fine"

        def opened(ends=()):
            """The app opened anew for a minute; ends: those being read as it ended, one after another."""
            with ended():
                pass
            asked.clear()
            with reading(words):
                until(idle)
                early = [*asked]
                self.open_for(phone_words.SOON)
                until(lambda: idle() and said(pid) is None)
                self.open_for(60 - phone_words.SOON)
                time.sleep(0.1)
                until(idle)
            db = dbm.connect()
            for doc in ends:
                ocr.begin(db, docs[doc])
            db.close()
            return early, [*asked]
        db = dbm.connect()
        for doc in docs.values():   # the app ended as each was read
            ocr.begin(db, doc)
        db.close()
        self.assertEqual(opened(), ([], [503, 502]))
        self.assertEqual((state(docs["Scan"]), text(docs["Deadly"])["tries"]), ("found", 2))
        self.assertEqual(opened(), ([], [502]))
        self.assertEqual(state(docs["Deadly"]), "failed")
        self.assertEqual(opened(), ([], []), "and never again")

    def test_back_on_the_screen(self):
        """The app left and opened again, never ended: a new opening too, but no sooner for being told twice."""
        pid, asked = new_profile(), []
        brought(pid, {"Deadly.jpg": page(502)})

        def words(picture):
            asked.append(picture.width)
            raise RuntimeError("as if it died")
        for n in (1, 2, 3, 3):
            with reading(words):
                self.open_for(phone_words.SOON)
                until(lambda: len(asked) == n and judged())
                for _ in range(3):
                    phone_words.go_on()
                    self.open_for(phone_words.SOON)
                time.sleep(0.1)
                self.assertEqual(len(asked), n)

    def test_one_that_kills_its_reader(self):
        """Tried again after every other one, not twice in ten minutes of the app being open, and after three times done with."""
        pid, asked = new_profile(), []
        docs = brought(pid, {"Oldest.jpg": page(500), "Older.jpg": page(501), "Deadly.jpg": page(502)})

        def words(picture):
            asked.append(picture.width)
            if picture.width == 502:
                raise RuntimeError("as if it died")
            return "these words are fine"
        with reading(words):
            for n in range(1, 4):
                until(lambda: len(asked) == 2 + n and judged() and state(docs["Oldest"]) == "found")
                phone_words.go_on()   # (woken, as by a document added)
                time.sleep(0.1)
                self.assertEqual(asked, [502, 501, 500] + [502] * (n - 1))
                self.assertIsNone(said(pid))
                self.assertEqual((text(docs["Deadly"])["state"], text(docs["Deadly"])["tries"]), ("failed" if n == 3 else "reading", n))
                self.open_for(phone_words.AGAIN)
        self.assertEqual(text(docs["Deadly"])["why"], "error")

    def deadly_fifth(self, asked):
        """Words of pages 1, 2, …, of which the fifth kills the reader."""
        def words(picture):
            asked.append(picture.width)
            if picture.width == 805:
                raise RuntimeError("as if it died")
            return f"the words of page {picture.width - 800}"
        return words

    def test_a_page_that_kills_its_reader(self):
        """Tried three times, then it counts as one that couldn't be read, and those after it are read at once."""
        pid, asked = new_profile(), []
        doc = brought(pid, {"Six.pdf": pdfdoc.from_jpegs([(page(801 + n), 0) for n in range(6)])})["Six"]
        with reading(self.deadly_fifth(asked)):
            for n in (1, 2, 3):
                until(lambda: asked.count(805) == n and judged())
                if n < 3:
                    self.assertEqual((state(doc), text(doc)["tries"], asked[-1]), ("reading", n, 805))
                    self.assertEqual(listed(pid, "words"), [], "not found by what's read of it so far")
                    self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/documents/{doc}").json()["words_said"],
                                     "The words in this document haven't been read yet, so search finds it by its title and details only.")
                    self.open_for(phone_words.AGAIN)
            until(lambda: state(doc) == "found")
        self.assertEqual(asked, [801, 802, 803, 804, 805, 805, 805, 806])
        self.assertEqual({k: text(doc)[k] for k in ("source", "why", "pages", "read", "capped", "body")},
                         {"source": "ocr", "why": "unread:1", "pages": 6, "read": 6, "capped": None, "body": "\n\n".join(f"the words of page {n}" for n in (1, 2, 3, 4, 6))})
        self.assertEqual([x["id"] for x in listed(pid, "words")], [doc])
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/documents/{doc}").json()["words_said"],
                         "Not all the words of 1 of 6 pages could be read, so the search may not find them.")

    def test_a_first_and_a_last_page_that_kill_it(self):
        pid = new_profile()
        files = {"Last": [811, 812, 813], "First": [823, 822, 821], "Alone": [833], "Wound and it": [840, 843]}

        def words(picture):
            if picture.width % 10 == 3:
                raise RuntimeError("as if it died")
            return "" if picture.width == 840 else "these words are fine"
        docs = {}
        with reading(words):
            for title, widths in files.items():
                docs.update(brought(pid, {f"{title}.pdf": pdfdoc.from_jpegs([(page(n), 0) for n in widths])}))
                until(lambda: self.open_for(phone_words.AGAIN) or judged() and state(docs[title]) not in ("reading", None))
        self.assertEqual({t: tuple(text(d)[k] for k in ("state", "why", "pages", "read")) for t, d in docs.items()},
                         {"Last": ("found", "unread:1", 3, 3), "First": ("found", "unread:1", 3, 3), "Alone": ("failed", "error", None, None), "Wound and it": ("none", "unread:1", 2, 2)})
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/documents/{docs['Alone']}").json()["words_said"],
                         "The words in this document couldn't be read, so search finds it by its title and details only.")

    def test_one_page_after_another_that_kills_it(self):
        """It's done with after three such pages, however many it has."""
        pid, asked = new_profile(), []
        doc = brought(pid, {"All.pdf": pdfdoc.from_jpegs([(page(801 + n), 0) for n in range(30)])})["All"]

        def words(picture):
            asked.append(picture.width)
            raise RuntimeError("as if it died")
        with reading(words):
            until(lambda: self.open_for(phone_words.AGAIN) or state(doc) == "failed")
        self.assertEqual((asked, text(doc)["why"]), ([801] * 3 + [802] * 3 + [803] * 3, "error"))

    def test_a_fault_of_the_phones_part_way(self):
        """Its words die of the app's own page too: no try is counted, however long that lasts, and it goes on at the page it was at."""
        pid, asked, well = new_profile(), [], []
        doc = brought(pid, {"Six.pdf": pdfdoc.from_jpegs([(page(801 + n), 0) for n in range(6)])})["Six"]

        def words(picture):
            asked.append(picture.width)
            if not well and picture.width >= 805:
                raise RuntimeError("as if it died")
            return f"the words of page {picture.width - 800}"

        def own():
            if not well:
                raise RuntimeError("as if it died")
            return ""
        with reading(words, own=own):
            for n in range(1, 7):
                until(lambda: len(asked) == 4 + n and judged())
                self.assertEqual((state(doc), text(doc)["tries"], len(json.loads(text(doc)["body"])["texts"])), ("reading", 0, 4))
                self.assertIsNone(said(pid))
                if n == 6:
                    well.append(True)
                self.open_for(phone_words.AGAIN)
            until(lambda: state(doc) == "found")
        self.assertEqual((asked, text(doc)["read"], text(doc)["why"], text(doc)["body"].count("the words of page")), ([801, 802, 803, 804] + [805] * 7 + [806], 6, None, 6))

    def test_two_that_each_kill_their_reader(self):
        """And nothing else is there to read: each is tried three times all the same, the app left and opened again in between."""
        pid, asked = new_profile(), []
        docs = brought(pid, {"One.jpg": page(501), "Other.jpg": page(502)})

        def words(picture):
            asked.append(picture.width)
            raise RuntimeError("as if it died")
        with reading(words):
            for n in (1, 2, 3):
                until(lambda: len(asked) == 2 * n and judged())
                if n < 3:
                    self.assertEqual({t: text(d)["tries"] for t, d in docs.items()}, {"One": n, "Other": n})
                phone_words.pause()
                phone_words.go_on()
                self.open_for(phone_words.SOON)
            until(lambda: {state(d) for d in docs.values()} == {"failed"})
            for _ in range(3):
                self.open_for(phone_words.AGAIN)
                time.sleep(0.05)
        self.assertEqual(sorted(asked), [501] * 3 + [502] * 3)

    def test_the_apps_own_page_cut_off(self):
        """Something else is read, or the app is left, before it's known whose fault it was: that's asked again before anything else is read."""
        pid, asked, owns, go = new_profile(), [], [], threading.Event()
        self.addCleanup(go.set)
        docs = brought(pid, {"Fine.jpg": page(501), "Deadly.jpg": page(502)})

        def words(picture):
            asked.append(picture.width)
            if picture.width == 502:
                raise RuntimeError("as if it died")
            return "these words are fine"

        def own():
            owns.append(len(asked))
            go.wait(20)
            return ""
        with reading(words, own=own):
            for n in (1, 2):
                until(lambda: len(owns) == n)
                phone_words.pause()
                until(idle)
                self.assertEqual((asked, bool(phone_words._unsure)), ([502], True))
                if n == 2:
                    go.set()
                phone_words.go_on()
            until(lambda: state(docs["Fine"]) == "found")
            self.assertEqual((asked, set(owns), len(owns), text(docs["Deadly"])["tries"]), ([502, 501], {1}, 3, 1))

    def test_one_given_up_that_cant_be_saved(self):
        """It's done with once it can be, without being read again."""
        pid, asked, real, fails = new_profile(), [], ocr.keep, [1, 1]
        doc = brought(pid, {"Deadly.jpg": page(502)})["Deadly"]

        def words(picture):
            asked.append(picture.width)
            raise RuntimeError("as if it died")

        def keep(*a):
            if fails:
                fails.pop()
                raise sqlite3.OperationalError("database or disk is full")
            return real(*a)
        with mock.patch.object(ocr, "keep", keep), reading(words):   # weakened: a disk can't be filled up here
            until(lambda: self.open_for(phone_words.AGAIN) or state(doc) == "failed")
        self.assertEqual((asked, fails, text(doc)["why"]), ([502] * 3, [], "error"))

    def test_a_write_that_fails(self):
        """What was read is saved once it can be, without its pages being read again; the try isn't counted meanwhile."""
        pid, asked, real = new_profile(), [], (ocr.keep, phone_words._settle)
        doc = brought(pid, {"Two.pdf": pdfdoc.from_jpegs([(page(1), 0), (page(2), 0)])})["Two"]
        for what in ("the words", "the try taken back too"):
            fails = [sqlite3.OperationalError("database or disk is full")] * 3

            def keep(*a):
                if fails:
                    raise fails.pop()
                return real[0](*a)

            def settle(*a):
                if len(fails) == 2 and what != "the words":
                    raise sqlite3.OperationalError("database or disk is full")
                return real[1](*a)
            with self.subTest(what), mock.patch.object(ocr, "keep", keep), mock.patch.object(phone_words, "_settle", settle):   # weakened: a disk can't be filled up here
                with reading(lambda p: asked.append(p.width) or "two words"):
                    until(lambda: len(fails) == 2 and idle())
                    self.assertIsNone(said(pid))
                    if what != "the words":
                        self.assertEqual({d: its.tries for d, its in phone_words._owed.items()}, {doc: 0})
                        phone_words.go_on()
                        time.sleep(0.1)
                        self.assertEqual(len(fails), 2)   # not before the try is taken back
                        settle = real[1]
                        phone_words._settle = settle
                    for left in (1, 0):
                        phone_words.go_on()
                        until(lambda: len(fails) == left and idle())
                        self.assertEqual((state(doc), text(doc)["tries"]), ("reading", 0))
                    phone_words.go_on()
                    until(lambda: state(doc) == "found")
                self.assertEqual((asked, text(doc)["tries"], text(doc)["body"]), ([1, 2], 1, "two words\n\ntwo words"))
            asked.clear()
            db = dbm.connect()
            db.execute("DELETE FROM document_text")
            db.close()

    def open_for(self, seconds):
        """The app open for that long."""
        with phone_words._lock:
            phone_words._open.before += seconds
        ocr.wake()

    def test_the_time_it_isnt_open_doesnt_count(self):
        now = [100.0]
        with mock.patch.object(phone_words.time, "monotonic", lambda: now[0]):   # weakened: nobody waits ten minutes here
            opened = phone_words._Open()
            now[0] += 5
            opened.pause()
            now[0] += 5000
            opened.pause()
            self.assertEqual(opened(), 5)
            opened.go_on()
            now[0] += 2
            opened.go_on()
            self.assertEqual(opened(), 7)

    def test_after_a_start(self):
        """One that ended the whole app isn't read as soon as it opens again."""
        pid, asked = new_profile(), []
        docs = brought(pid, {"Older.jpg": page(501), "Deadly.jpg": page(502)})
        db = dbm.connect()
        ocr.begin(db, docs["Deadly"])
        db.close()
        with reading(lambda p: asked.append(p.width) or "two words"):
            until(lambda: state(docs["Older"]) == "found")
            phone_words.go_on()
            time.sleep(0.1)
            self.assertEqual(asked, [501])
            self.open_for(phone_words.AGAIN)
            until(lambda: text(docs["Deadly"])["state"] == "found")

    def test_a_fault_of_the_phones(self):
        """Its words don't start: no document is given up for it, however long that lasts, and all are read once they do."""
        pid, asked = new_profile(), []
        docs = brought(pid, {"One.jpg": page(1), "Two.jpg": page(2), "Letter.pdf": layered("Your appointment is on the second floor of the building"), "Three.jpg": page(3)})

        def never(picture):
            asked.append(picture.width)
            raise OSError("Tesseract didn't start")
        with reading(never, own=lambda: never(mock.Mock(width=0))):
            for n in range(12):
                until(judged)
                self.open_for(phone_words.AGAIN)
                time.sleep(0.05)
        self.assertGreater(len(asked) - asked.count(0), 6)
        self.assertEqual(text(docs["Letter"])["state"], "found")
        for t in ("One", "Two", "Three"):
            self.assertEqual((text(docs[t]) or {"state": "reading"})["state"], "reading")
        self.open_for(phone_words.AGAIN)
        with reading(lambda p: "read at last"):
            until(lambda: said(pid) is None and {state(d) for d in docs.values()} == {"found"})

    def test_its_own_file(self):
        """One that can't be opened just now is read later; one that isn't there or doesn't decrypt is missing. The others are read."""
        pid = new_profile()
        docs = brought(pid, {"Fine.jpg": page(1), "Damaged.jpg": page(2), "Gone.jpg": page(3), "Busy.jpg": page(4), "Unread.jpg": page(5)})
        paths = {t: crypto.dec(rows("SELECT path FROM documents WHERE id=?", d)[0]["path"]) for t, d in docs.items()}
        os.remove(paths["Gone"])
        with open(paths["Damaged"], "r+b") as f:
            f.seek(-1, os.SEEK_END)
            last = f.read(1)[0]
            f.seek(-1, os.SEEK_END)
            f.write(bytes([last ^ 1]))
        real, bad = crypto.iter_file, {paths["Busy"]: errno.EMFILE, paths["Unread"]: errno.EIO}

        def iter_file(path, *a, **kw):
            if path in bad:
                raise OSError(bad[path], os.strerror(bad[path]))
            return real(path, *a, **kw)
        with reading(lambda p: "two words"):
            with mock.patch.object(crypto, "iter_file", iter_file):   # weakened: a phone's file system doesn't fail when asked to
                until(lambda: state(docs["Fine"]) == "found")
                phone_words.go_on()
                time.sleep(0.1)
                self.assertEqual({t: (text(docs[t]) or {}).get("why") for t in docs}, {"Fine": None, "Damaged": "missing", "Gone": "missing", "Busy": None, "Unread": None})
                self.assertIsNone(said(pid))
            phone_words.go_on()
            until(lambda: all(state(docs[t]) == "found" for t in ("Fine", "Busy", "Unread")))

    def test_a_pdfs_own_words_with_nothing_to_read_pictures_with(self):
        pid = new_profile()
        docs = brought(pid, {"Letter.pdf": layered("Your appointment is on the second floor of the building"), "Scan.pdf": pdfdoc.from_jpegs([(page(2), 0)]), "Photo.jpg": page(1)})
        with reading(None):
            until(lambda: state(docs["Letter"]) == "found")
            until(lambda: said(pid) is None)
        self.assertEqual(text(docs["Letter"])["source"], "layer")

    def test_with_nothing_to_read_with_none_is_given_up(self):
        pid = new_profile()
        doc = brought(pid, {"Photo.jpg": page(1)})["Photo"]
        for start, words in ((None, None), (reader.in_thread, None), (mock.Mock(side_effect=OSError), None)):
            for _ in range(4):
                with reading(words, start=start):
                    until(lambda: idle() and said(pid) is None)
                    phone_words.go_on()
                    time.sleep(0.05)
        self.assertEqual((text(doc)["state"], text(doc)["tries"], text(doc)["body"]), ("reading", 0, None))
        with reading(lambda p: "read at last"):
            until(lambda: state(doc) == "found")

    def test_how_many_wait(self):
        pid, go = new_profile(), threading.Event()
        self.addCleanup(go.set)
        docs = brought(pid, {"One.jpg": page(1), "Two.jpg": page(2), "Three.jpg": page(3)})
        self.assertIsNone(said(pid))   # paused

        def words(picture):
            until(lambda: picture.width == 3 or go.is_set())
            return "two words"
        with reading(words):
            until(lambda: state(docs["Three"]) == "found")
            self.assertEqual(said(pid), "Reading the words in 2 documents")
            self.assertIsNone(said(new_profile()))
            go.set()
            until(lambda: said(pid) is None)


class Ended(Forgetful):
    """The app ended by the phone, without a word, while a document is read."""
    def setUp(self):
        self.pid, self.asked = new_profile(), []

    def opening(self, doc, at=(), ends=True):
        """Opened, and read until it's asked for one of the pages at, by its picture's width, or until it's read; then the app is ended there, or left
        first (not ends) and ended after. What was written down by then is all there is of it at the next opening."""
        there, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def words(picture):
            if not go.is_set():   # (a reader that's a thread goes on for a moment, unheard)
                self.asked.append(picture.width)
            if picture.width in at:
                there.set()
                go.wait(20)
            return f"the words of page {picture.width - 1000}"
        with reading(words):
            with phone_words._lock:
                phone_words._open.before += phone_words.SOON
            ocr.wake()
            until(lambda: there.is_set() or state(doc) in ("found", "none", "failed"))
            time.sleep(0.1)   # (the page before is written down while the reader is at this one)
            left = rows("SELECT * FROM document_text WHERE doc_id=?", doc)
            if not there.is_set():
                return True
            phone_words.pause()
            go.set()
            until(idle)
        with ended() as db:
            if ends:
                db.execute("DELETE FROM document_text WHERE doc_id=?", (doc,))
                for x in left:
                    db.execute(f"INSERT INTO document_text({', '.join(x)}) VALUES({', '.join('?' * len(x))})", tuple(x.values()))
        return False

    def scan(self, n, first=1001):
        return pdfdoc.from_jpegs([(page(first + i), 0) for i in range(n)])

    def test_a_long_one_a_minute_at_a_time(self):
        """A hundred pages, a dozen read at each opening and the app ended then: read after a few, and no page is lost or given up."""
        doc = brought(self.pid, {"Long.pdf": self.scan(100)})["Long"]
        n = 0
        while not self.opening(doc, at={(self.asked or [1000])[-1] + 12}):
            n += 1
            self.assertLess(n, 20)
            self.assertIn(ocr.text_state("pdf", state(doc), text(doc)["tries"]), ("off", "waiting"))   # (off: closed)
            self.assertEqual(listed(self.pid, "words"), [])
        got = text(doc)
        self.assertEqual((got["state"], got["read"], got["why"], got["capped"]), ("found", 100, None, None))
        self.assertEqual(got["body"], "\n\n".join(f"the words of page {i + 1}" for i in range(100)))
        self.assertLessEqual(len(self.asked), 100 + n * (phone_words.EACH + 1))
        self.assertEqual([x["id"] for x in listed(self.pid, "words")], [doc])

    def test_left_first(self):
        """Nothing that was read is read again."""
        doc = brought(self.pid, {"Nine.pdf": self.scan(9)})["Nine"]
        for at in (1004, 1005, 1009):
            self.assertFalse(self.opening(doc, {at}, ends=False))
            self.assertEqual(text(doc)["tries"], 0)
        self.assertTrue(self.opening(doc))
        self.assertEqual(self.asked, [1001, 1002, 1003, 1004, 1004, 1005, 1005, 1006, 1007, 1008, 1009, 1009])
        self.assertEqual((text(doc)["read"], text(doc)["body"].count("the words of page")), (9, 9))

    def test_the_time_it_may_take_in_all(self):
        """Fifteen minutes over all its openings, a server's five elsewhere (in its answers too): one that has had less is read on, and one that has had them is done with, its pages kept."""
        self.assertEqual((ocr.MAX_SECONDS, phone_words.SECONDS), (300, 900))
        for spent, read, capped in ((850, 9, None), (900, 7, "time")):
            with self.subTest(spent):
                self.pid = new_profile()
                doc = brought(self.pid, {f"After {spent}.pdf": self.scan(9)})[f"After {spent}"]
                self.assertFalse(self.opening(doc, {1008}, ends=False))
                db = dbm.connect()
                so_far = json.loads(text(doc)["body"])
                db.execute("UPDATE document_text SET body=? WHERE doc_id=?", (crypto.enc(json.dumps({**so_far, "spent": spent})), doc))
                db.close()
                self.assertTrue(self.opening(doc))
                self.assertEqual({k: text(doc)[k] for k in ("state", "pages", "read", "capped")}, {"state": "found", "pages": 9, "read": read, "capped": capped})

    def test_a_page_the_app_ends_with_each_time(self):
        """Given up after three times, but for the first, of which nobody knows the page; those after it are read."""
        doc = brought(self.pid, {"Nine.pdf": self.scan(9)})["Nine"]
        n = 0
        while not self.opening(doc, {1004}):
            n += 1
            self.assertLess(n, 6)
        self.assertEqual(self.asked.count(1004), 4)
        self.assertEqual((text(doc)["state"], text(doc)["read"], text(doc)["why"], text(doc)["body"].count("the words of page")), ("found", 9, "unread:1", 8))
        photo = brought(self.pid, {"Photo.jpg": page(1500)})["Photo"]
        self.asked.clear()
        while not self.opening(photo, {1500}):
            self.assertLess(len(self.asked), 4)
        self.assertEqual((len(self.asked), state(photo)), (3, "failed"))

    def test_a_first_page_the_app_ends_with_each_time(self):
        """How many pages there are is known by then, so the others are read."""
        doc = brought(self.pid, {"Four.pdf": self.scan(4)})["Four"]
        while not self.opening(doc, {1001}):
            self.assertLess(len(self.asked), 6)
        self.assertEqual((self.asked, text(doc)["state"], text(doc)["read"], text(doc)["why"]), ([1001] * 3 + [1002, 1003, 1004], "found", 4, "unread:1"))

    def test_one_that_ends_it_as_its_opened(self):
        """Before a page of it is known: done with after three times, whether the reader dies or the whole app ends."""
        opened, real = [], ocr._handed_pdf

        def dies(*args):
            opened.append(1)
            raise RuntimeError("as if it died")
        with mock.patch.object(ocr, "_handed_pdf", dies):   # weakened: no made-up PDF does this in every version of pypdf
            doc = brought(self.pid, {"Reader.pdf": self.scan(1)})["Reader"]
            with reading(lambda picture: ""):
                until(lambda: Words.open_for(self, phone_words.AGAIN) or state(doc) == "failed")
        self.assertEqual(len(opened), 3)
        there, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def ends(*args):
            opened.append(1)
            there.set()
            go.wait(20)
            return real(*args)
        opened.clear()
        with mock.patch.object(ocr, "_handed_pdf", ends):   # weakened: the same, of the whole app
            doc = brought(self.pid, {"App.pdf": self.scan(2)})["App"]
            for n in (1, 2, 3):
                with reading(lambda picture: ""):
                    Words.open_for(self, phone_words.SOON)
                    until(there.is_set)
                    left = rows("SELECT tries FROM document_text WHERE doc_id=?", doc)[0]["tries"]
                    phone_words.pause()
                    go.set()
                    until(idle)
                self.assertEqual(left, n)
                there.clear(), go.clear()
                with ended() as db:
                    db.execute("UPDATE document_text SET tries=? WHERE doc_id=?", (left, doc))
            with reading(lambda picture: ""):
                Words.open_for(self, phone_words.SOON)
                until(lambda: state(doc) == "failed")
        self.assertEqual((len(opened), text(doc)["why"]), (3, "error"))

    def test_a_page_no_opening_is_long_enough_for(self):
        """It's cut off each time, and holds no other up: the next opening begins with one that had no turn, or whose turn is the longest ago."""
        docs = brought(self.pid, {"Oldest.jpg": page(1501), "Older.jpg": page(1502), "Slow.jpg": page(1503)})
        for doc, at, asked in (("Slow", 1503, [1503]), ("Older", 1502, [1502]), ("Oldest", 1501, [1501]), ("Slow", 1503, [1503])):
            self.asked.clear()
            self.assertFalse(self.opening(docs[doc], {at}, ends=False))
            self.assertEqual((self.asked, text(docs[doc])["tries"]), (asked, 0))
        self.asked.clear()
        self.assertFalse(self.opening(docs["Slow"], {1503}, ends=False))
        self.assertEqual((self.asked, state(docs["Older"]), state(docs["Oldest"])), ([1502, 1501, 1503], "found", "found"))

    def test_one_whose_pages_are_all_there(self):
        """The app left once before the reader's last word, and ended there at each opening after: done with after three times, its words kept."""
        for name, raw, n in (("Three.pdf", self.scan(3), 3), ("Photo.jpg", page(1504), 1)):
            with self.subTest(name):
                doc = next(iter(brought(self.pid, {name: raw}).values()))
                opened, real, there, go = [], ocr.read_handed, threading.Event(), threading.Event()
                self.addCleanup(go.set)

                def last_word(*args, real=real, there=there, go=go, opened=opened):
                    got = real(*args)
                    opened.append(1)
                    there.set()
                    go.wait(20)
                    return got
                for left in (True, False, False, False, False):
                    with mock.patch.object(ocr, "read_handed", last_word), reading(lambda picture: "these words are fine"):   # weakened: only held at its end
                        Words.open_for(self, phone_words.SOON)
                        until(lambda: there.is_set() or state(doc) not in ("reading", None))
                        if not there.is_set():
                            break
                        until(lambda: len(phone_words._reads.texts) == n)
                        tries = 0 if left else text(doc)["tries"]
                        phone_words.pause()
                        go.set()
                        until(idle)
                    there.clear(), go.clear()
                    with ended() as db:
                        db.execute("UPDATE document_text SET tries=? WHERE doc_id=?", (tries, doc))
                self.assertEqual((len(opened), text(doc)["state"], text(doc)["why"], text(doc)["read"], text(doc)["body"]),
                                 (4, "found", None, n, "\n\n".join(["these words are fine"] * n)))

    def test_a_file_no_opening_is_long_enough_to_copy(self):
        """Its turn is noted before it's copied, and without a try."""
        docs = brought(self.pid, {"Older.jpg": page(1502), "Big.jpg": page(1503)})
        big, copied, real = crypto.dec(rows("SELECT path FROM documents WHERE id=?", docs["Big"])[0]["path"]), threading.Event(), crypto.iter_file

        def slow(path, *args, **kw):
            for piece in real(path, *args, **kw):
                if path == big:
                    copied.set()
                    until(phone_words._paused.is_set)
                yield piece
        with mock.patch.object(crypto, "iter_file", slow):   # weakened: only slower, for one file
            for turn in ("Big", "Older"):
                with reading(lambda picture: self.asked.append(picture.width) or "these words are fine"):
                    until(lambda: copied.is_set() if turn == "Big" else state(docs["Older"]) == "found")
                if turn == "Big":
                    self.assertEqual((self.asked, text(docs["Big"])["tries"], text(docs["Older"])), ([], 0, []))
                    with ended():
                        copied.clear()
        self.assertEqual(self.asked, [1502])

    def other_file(self, doc, raw):
        """The document's file is another from here on."""
        path = crypto.dec(rows("SELECT path FROM documents WHERE id=?", doc)[0]["path"])
        crypto.write_file(path, raw)

    def test_only_the_same_files_pages(self):
        """The document's file is another by then, or what's written down is another document's or damaged: read from its first page."""
        for what in ("another file", "another document's", "damaged", "not a reading's"):
            with self.subTest(what):
                self.pid = new_profile()
                docs = brought(self.pid, {f"{what}.pdf": self.scan(9)})
                doc = docs[what]
                self.assertFalse(self.opening(doc, {1008}, ends=False))
                self.assertIsNotNone(text(doc)["body"])
                db = dbm.connect()
                if what == "another file":
                    self.other_file(doc, self.scan(9, 1101))
                elif what == "another document's":
                    kept_of = json.loads(text(doc)["body"])
                    db.execute("UPDATE document_text SET body=? WHERE doc_id=?", (crypto.enc(json.dumps({**kept_of, "content": "0" * 64, "texts": ["not its words"] * 5})), doc))
                else:
                    db.execute("UPDATE document_text SET body=? WHERE doc_id=?", ("scrap" if what == "damaged" else crypto.enc(json.dumps({"texts": [1]})), doc))
                db.close()
                self.asked.clear()
                self.assertTrue(self.opening(doc))
                first = 1101 if what == "another file" else 1001
                self.assertEqual(self.asked, [first + i for i in range(9)])
                self.assertEqual(text(doc)["body"], "\n\n".join(f"the words of page {first - 1000 + i}" for i in range(9)))

    def test_another_file_while_its_pages_are_in_memory(self):
        doc, go, seen = brought(self.pid, {"Nine.pdf": self.scan(9)})["Nine"], threading.Event(), []
        self.addCleanup(go.set)

        def words(picture):
            seen.append(picture.width)
            if picture.width == 1004:
                go.wait(20)
            return f"the words of page {picture.width - 1000}"
        with reading(words):
            until(lambda: 1004 in seen and len(phone_words._reads.texts) == 3)   # (the reader is a page ahead of what's heard of it)
            phone_words.pause()
            go.set()
            until(idle)
            self.assertEqual(len(phone_words._partly[doc].texts), 3)
            self.other_file(doc, self.scan(3, 1101))
            seen.clear()
            phone_words.go_on()
            until(lambda: state(doc) == "found")
        self.assertEqual((seen, text(doc)["read"]), ([1101, 1102, 1103], 3))

    def test_removed_and_undone(self):
        """What's written down goes with it, and nothing of it comes back once it's read on."""
        doc = brought(self.pid, {"Nine.pdf": self.scan(9)})["Nine"]
        self.assertFalse(self.opening(doc, {1008}, ends=False))
        iid = rows("SELECT import_id FROM documents WHERE id=?", doc)[0]["import_id"]
        self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/imports/{iid}/undo").status_code, 200)
        its = phone_words._Partly(doc, self.pid)
        its.content, its.texts = "x", ["the words of page 1"]
        db = dbm.connect()
        self.assertFalse(phone_words._turn_noted(db, its) or phone_words._begin(db, its))
        phone_words._take_back(db, its)
        phone_words._note(db, its)
        db.close()
        self.assertEqual(text(doc), [])

    def test_while_another_writes(self):
        """What can't be written down now doesn't hold up the pages, nor a write that waits."""
        doc, db = brought(self.pid, {"Twelve.pdf": self.scan(12)})["Twelve"], dbm.connect()
        its = phone_words._Partly(doc, self.pid)
        its.content, its.texts = "x", ["the words of page 1"] * 6
        self.assertTrue(phone_words._turn_noted(db, its) and phone_words._begin(db, its))
        its.at, was, other = 0, text(doc)["body"], dbm.connect()
        its.texts.append("another")
        with mock.patch.object(phone_words, "HOLD", 0), dbm.transaction(other):   # weakened: only to wait a moment less
            phone_words._note(db, its)
        self.assertEqual((text(doc)["body"], its.at, db.execute("PRAGMA busy_timeout").fetchone()[0]), (was, 0, dbm.PHONE_WAIT * 1000))
        phone_words._note(db, its)
        self.assertEqual((len(json.loads(text(doc)["body"])["texts"]), its.at), (7, 7))
        other.close()
        db.close()


class Slow:
    """The phone's words, that take until they're let go: how often they were asked for."""
    def __init__(self):
        self.asked, self.go = 0, threading.Event()

    def __call__(self, picture):
        self.asked += 1
        while not self.go.is_set():
            time.sleep(0.01)
        return "read in the end"


class GivesWay(Forgetful):
    def setUp(self):
        self.pid, self.slow = new_profile(), Slow()
        self.addCleanup(self.slow.go.set)
        self.doc = brought(self.pid, {"Photo.jpg": page(1)})["Photo"]

    def being_read(self, n=1):
        until(lambda: self.slow.asked == n and sandbox._reading)

    def read_after(self):
        self.slow.go.set()
        until(lambda: state(self.doc) == "found")
        self.assertEqual(text(self.doc)["tries"], 1)   # what was cut short doesn't count

    def test_an_import(self):
        with reading(self.slow):
            for n in range(1, 5):   # more often than it's tried
                self.being_read(n)
                began = time.monotonic()
                with sandbox.nameless() as (f, fd):
                    f.write(layered("One page"))
                    size = f.tell()
                    f.close()
                    self.assertEqual(sandbox.run("server.ocr:counting", handed.Handed(fd, 0, size, "document.pdf")), 1)
                self.assertLess(time.monotonic() - began, 2)
            self.read_after()

    def test_a_long_one_doesnt_hold_up_the_others_and_gets_on(self):
        """Cut off again and again: the older one is read, and the long one a page further each time."""
        long = brought(self.pid, {"Long.pdf": pdfdoc.from_jpegs([(page(600 + n), 0) for n in range(6)])})["Long"]
        asked, stop_at = [], threading.Event()

        def words(picture):
            asked.append(picture.width)
            while picture.width >= 600 and len(asked) % 2 == 0 and not stop_at.is_set():
                time.sleep(0.01)
            return f"the words of {picture.width}"
        with reading(words):
            until(lambda: asked == [600, 601] and phone_words._reads.texts)   # (the first page's words are here, not only read)
            phone_words.pause()
            until(lambda: idle())
            self.assertEqual(phone_words._partly[long].texts, ["the words of 600"])
            phone_words.go_on()
            until(lambda: state(self.doc) == "found")
            until(lambda: asked == [600, 601, 1, 601])
            phone_words.pause()
            until(lambda: idle())
            phone_words.go_on()
            stop_at.set()
            until(lambda: state(long) == "found")
        got = text(long)
        self.assertEqual((asked, got["body"], got["pages"], got["read"], got["tries"]),
                         ([600, 601, 1, 601, 601, 602, 603, 604, 605], "\n\n".join(f"the words of {600 + n}" for n in range(6)), 6, 6, 1))
        self.assertEqual(phone_words._partly, {})

    def half_read(self):
        """A document cut off with a page of it in memory."""
        long = brought(self.pid, {"Long.pdf": pdfdoc.from_jpegs([(page(700), 0), (page(701), 0)])})["Long"]

        def words(picture):
            until(lambda: picture.width == 700 or self.slow.go.is_set())
            return "two words"
        with reading(words):
            until(lambda: phone_words._reads and phone_words._reads.doc == long and phone_words._reads.texts)
        self.assertEqual(list(phone_words._partly), [long])
        return long

    def test_the_pages_in_memory_go(self):
        for end in ("undo", "profile", "restore", "stop"):
            with self.subTest(end):
                self.tearDown()
                self.pid = new_profile()
                long = self.half_read()
                phone_words.forget(["another"])
                phone_words.forget(pid=self.pid + 1000)
                self.assertEqual(list(phone_words._partly), [long])
                if end == "undo":
                    iid = rows("SELECT import_id FROM documents WHERE id=?", long)[0]["import_id"]
                    self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/imports/{iid}/undo").status_code, 200)
                elif end == "profile":
                    phone_words.forget(pid=self.pid)
                elif end == "restore":
                    phone_backup._forget()
                else:
                    with ended():
                        pass
                self.assertEqual(phone_words._partly, {})

    def test_forgotten_while_its_read(self):
        with reading(self.slow):
            self.being_read()
            its = phone_words._reads
            phone_words.forget(pid=self.pid)
            self.being_read(2)
            self.assertTrue(its.gone and phone_words._reads is not its and not its.texts)
            self.read_after()

    def test_from_the_first_moment_a_file_is_added_to_its_last(self):
        with reading(self.slow):
            self.being_read()
            with sandbox.named(("once", "a key")):
                until(lambda: idle())
                time.sleep(0.2)
                self.assertEqual((self.slow.asked, sandbox._reading), (1, None))
            self.being_read(2)
            self.read_after()

    def test_a_page_to_look_at(self):
        with reading(self.slow, lambda *_: PNG):
            self.being_read()
            r = inside("GET", f"/api/profiles/{self.pid}/phone/documents/{self.doc}/pages/1")
            self.assertEqual(r.status_code, 200, r.body)
            self.read_after()

    def test_pause(self):
        with reading(self.slow):
            self.being_read()
            phone_words.pause()
            until(lambda: idle() and text(self.doc)["tries"] == 0)
            time.sleep(0.2)
            self.assertEqual((self.slow.asked, said(self.pid)), (1, None))
            phone_words.go_on()
            self.being_read(2)
            self.read_after()

    def test_the_persons_stop_is_no_business_of_its(self):
        with reading(self.slow):
            self.being_read()
            self.assertIsNone(sandbox.stop())
            self.assertTrue(sandbox._reading and not sandbox._reading.stopped)
            self.read_after()

    def test_the_engines_stop(self):
        with reading(self.slow):
            self.being_read()
            thread = phone_words._thread
            phone_words.stop()
            self.addCleanup(lambda: (phone_words.start(), phone_words.pause()))
            self.assertFalse(thread.is_alive())
            self.assertEqual((text(self.doc)["tries"], text(self.doc)["body"]), (0, None))

    def test_undone_while_its_read(self):
        with reading(self.slow):
            self.being_read()
            iid = rows("SELECT import_id FROM documents WHERE id=?", self.doc)[0]["import_id"]
            self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/imports/{iid}/undo").status_code, 200)
            self.slow.go.set()
            until(lambda: idle())
        self.assertEqual((text(self.doc), kept(self.pid)), ([], NOTHING))


class Untrusted(Forgetful):
    PAGE = {"page": 0, "of": None, "text": "two words\nhere", "seen": True, "whole": True}

    def test_only_what_a_reading_says(self):
        for got in ({"state": "read", "pages": 3, "capped": None}, {"state": "read", "pages": None, "capped": "pages"}, {"state": "failed", "why": "time"}, {"state": "off"}):
            self.assertEqual(phone_words._ended(got), got)
        good = {"state": "read", "pages": 1, "capped": None}
        for got in (None, [], "read", {}, {"state": "read"}, {"state": ["read"]}, {**good, "more": 1}, {**good, "state": "found"}, {**good, "why": "time"}, {**good, "text": "x"},
                    {"state": "failed", "why": "Your password, please"}, {"state": "failed"}, {"state": "off", "why": "time"},
                    *({**good, "pages": n} for n in (-1, True, 1.5, "1", 10**9)), {**good, "capped": "words"}):
            with self.subTest(str(got)[:80]), self.assertRaises(ValueError):
                phone_words._ended(got)

    def its(self, *texts):
        its = phone_words._Partly("a document", 1)
        its.began = time.monotonic()
        its.texts += texts
        return its

    def test_how_many_pages_first(self):
        """Said once, before the first page of a reading, and it's no page: the tries of the one it's at stay."""
        its = self.its("a page of before")
        its.tries = 2
        self.assertTrue(its.page({"of": 3}))
        self.assertEqual((its.of, its.texts, its.tries), (3, ["a page of before"], 2))
        for got in ({"of": 3}, {"of": 4}):
            with self.assertRaises(ValueError):
                its.page(got)
        its = self.its()
        its.page({**self.PAGE, "of": 9})
        with self.assertRaises(ValueError):   # nor once a page was heard
            its.page({"of": 9})
        for of in (0, 1, -1, True, "6", 10**9):
            with self.subTest(of), self.assertRaises(ValueError):
                self.its("a page", "and another").page({"of": of})

    def test_only_the_next_page(self):
        for got, its in ((self.PAGE, self.its()), ({**self.PAGE, "page": 99, "text": "", "seen": False, "whole": False}, self.its(*[""] * 99)), ({**self.PAGE, "text": "x" * ocr.MAX_CHARS}, self.its())):
            its.page(got)
            self.assertEqual(its.texts[-1], got["text"])
        bad = [None, [], {}, {**self.PAGE, "more": 1}, *({**self.PAGE, "page": n} for n in (1, -1, True, False, 0.0, "0", None)), *({**self.PAGE, k: x} for k in ("seen", "whole") for x in (1, None, "yes")), {k: v for k, v in self.PAGE.items() if k != "whole"}, *({**self.PAGE, "of": n} for n in (0, -1, True, "6", 10**9)),
               *({**self.PAGE, "text": t} for t in (None, 5, "x" * (ocr.MAX_CHARS + 1), "a\0b", "a\x1b[2J", "a\x85b", "a\ud800b"))]
        for got in bad:
            with self.subTest(str(got)[:80]), self.assertRaises(ValueError):
                self.its().page(got)
        with self.assertRaises(ValueError):   # one too many, and one too long with those before it
            self.its(*[""] * 100).page({**self.PAGE, "page": 100})
        with self.assertRaises(ValueError):
            self.its("x" * ocr.MAX_CHARS).page({**self.PAGE, "page": 1})
        with self.assertRaises(ValueError):
            its = self.its("a", "b")
            its.last = {"state": "read", "pages": 1, "capped": None}
            its.answer()

    def test_one_that_dies_after_its_last_page(self):
        """No page more than it has, and what it read is kept."""
        its = self.its("two words", "and more")
        its.of = 2
        its.tries = ocr.TRIES
        its.give_up("pdf")
        self.assertTrue(its.over("pdf"))
        self.assertEqual(its.done_with("error"), {"state": "found", "source": "layer", "text": "two words\n\nand more", "pages": 2, "read": 2, "capped": None})

    def test_refused_and_nothing_of_it_kept(self):
        """What a reader that was taken over says, through the pipe: a made-up state, 10 MB of text, a message."""
        def saying(kind, body):
            turn = itertools.count()

            def start(job_fd, files_fd):
                if next(turn) % 2:   # the app's own page, read after each: nothing took that one's over
                    return reader.in_thread(job_fd, files_fd)
                r, w = os.pipe()

                def talk():
                    with contextlib.suppress(BrokenPipeError), os.fdopen(w, "wb") as out:
                        out.write(reader.HEAD.pack(1, reader.UP) + reader.HEAD.pack(1 + len(body), kind) + body)
                threading.Thread(target=talk, daemon=True).start()
                return r, lambda: None
            return start
        answers = [(reader.RESULT, reader.encode({"state": "diagnosed", "text": "gout"})), (reader.RESULT, reader.encode({"state": "read", "pages": 1, "capped": None, "text": "x" * 10**7})),
                   (reader.MESSAGE, reader.encode({**self.PAGE, "text": "x" * 10**7})), (reader.MESSAGE, reader.encode("hello")), (reader.PIECE, b"hello"), (reader.REFUSED, b"")]
        for kind, body in answers:
            with self.subTest(body[:30]):
                doc = brought(new_profile(), {"Photo.jpg": page(1)})["Photo"]
                with reading(None, start=saying(kind, body)):
                    for n in range(1, 4):
                        until(lambda: (text(doc) or {}).get("tries") == n and judged())
                        self.assertEqual({k: text(doc)[k] for k in ("why", "source", "pages", "body")},
                                         {"why": "error" if n == 3 else None, "source": None, "pages": None, "body": None})
                        with phone_words._lock:
                            phone_words._open.before += phone_words.AGAIN
                        ocr.wake()
                self.assertEqual(text(doc)["state"], "failed")
                self.tearDown()


if __name__ == "__main__":
    unittest.main(verbosity=1)
