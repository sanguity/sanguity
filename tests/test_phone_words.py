#!/usr/bin/env python3
"""Scans in the phone app: pages kept as one document (server/phone_add.py scan), and the words of scans, photos and PDFs read in
the background (server/phone_words.py, server/ocr.py read_handed).

- A scan is one PDF of its pages and one import, titled and dated as given, found by a word on any page, undone whole. When it
  can't be saved nothing of it is kept but the pages, which go once it's saved, given up, or at the next start.
- Words: a PDF's own, else those the phone's code reads off its pages; none; a reader that keeps dying costs one document only.
- An import, a page to look at, the app leaving the screen and its end each have what's being read ended at once, and none of
  them is counted as a try.
- What the reader says is checked: nothing a server's own reading wouldn't say is kept.

The phone's own code is stood in for. Fictional data only.

  python3 tests/test_phone_words.py
"""
import contextlib, errno, io, logging, os, struct, tempfile, threading, time, unittest
from unittest import mock

import test_phone_mode as mode   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import ROOT, TMP, inside

from server import clock, crypto, db as dbm, doc_add, handed, journal_photos, ocr, pdfdoc, phone, phone_add, phone_words, reader, sandbox   # noqa: E402

PLAIN = os.path.join(TMP, "temporary")
SCANNED = os.path.join(PLAIN, "scan")
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.jpg"), "rb") as f:
    JPEG = f.read()
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as f:
    PNG = f.read()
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


def scan(pid, title=None, day=None):
    return inside("POST", f"/api/profiles/{pid}/phone/scan", {"title": title, "day": day})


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


def kept(pid):
    """What there is of a profile's documents: rows and sealed files."""
    base = os.path.join(TMP, "profiles", str(pid))
    n = {t: rows(f"SELECT COUNT(*) AS n FROM {t} WHERE profile_id=?", pid)[0]["n"] for t in ("documents", "imports", "events", "edits", "doc_catalog")}
    return {**n, "files": sum(len(names) for _, _, names in os.walk(base)), "notes": rows("SELECT k FROM meta WHERE k LIKE 'phone_adding:%'")}


NOTHING = {"documents": 0, "imports": 0, "events": 0, "edits": 0, "doc_catalog": 0, "files": 0, "notes": []}


def until(ask, what="it never came", seconds=20):
    end = time.monotonic() + seconds
    while not (got := ask()):
        if time.monotonic() > end:
            raise AssertionError(what)
        time.sleep(0.01)
    return got


@contextlib.contextmanager
def reading(words, picture_of=None, start=reader.in_thread):
    """The app's reader with this as the phone's own code, and the words' thread going on."""
    ocr.words, ocr.picture_of, sandbox.reader = words, picture_of, start
    phone_words.go_on()
    try:
        yield
    finally:
        phone_words.pause()
        until(lambda: sandbox._reading is None)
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


class Forgetful(unittest.TestCase):
    """Each test's documents gone after it: the next test's are the only ones to read."""
    def tearDown(self):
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
            until(lambda: (text(got["doc"]) or {}).get("state") == "found")
        self.assertEqual({k: text(got["doc"])[k] for k in ("source", "pages", "read", "capped", "body")},
                         {"source": "ocr", "pages": 3, "read": 3, "capped": None, "body": "the first page\n\nzinnwaldite was found here\n\nthe last page"})
        self.assertEqual([x["id"] for x in listed(pid, "zinnwaldite")], [got["doc"]])
        self.assertEqual(rows("SELECT COUNT(*) AS n FROM results WHERE profile_id=?", pid), [{"n": 0}])   # nothing read is a record
        r = inside("POST", f"/api/profiles/{pid}/imports/{got['import']}/undo")
        self.assertEqual(r.status_code, 200, r.body)
        self.assertEqual((kept(pid), listed(pid), text(got["doc"])), (NOTHING, [], []))

    def test_what_its_called(self):
        pid = new_profile()
        for n, (title, want) in enumerate(((None, "Scanned page"), ("  ", "Scanned page"), ("x" * 200, "x" * 200))):
            leave(page(310 + n))
            self.assertEqual(scan(pid, title).json()["title"], want)
        leave(page(320), page(321), page(322))
        self.assertEqual(scan(pid).json()["title"], "Scan of 3 pages")
        self.assertEqual({x["day"] for x in listed(pid)}, {clock.today().isoformat()})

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

    def test_what_was_sent(self):
        pid = new_profile()
        leave(page(1))
        for body, words in (({"day": "05/03/2026"}, phone_add.DAY_SAID), ({"day": "2026-02-30"}, phone_add.DAY_SAID), ({"day": 5}, phone_add.DAY_SAID),
                            ({"day": "0001-01-01"}, phone_add.DAY_SAID), ({"title": "x" * 201}, "A title is at most 200 characters."),
                            ({"title": ["x"]}, "A title is at most 200 characters.")):
            r = inside("POST", f"/api/profiles/{pid}/phone/scan", body)
            self.assertEqual((r.status_code, r.json()["detail"], kept(pid)), (400, words, NOTHING), body)
        self.assertEqual(scan(pid + 1000).status_code, 404)
        self.assertEqual(os.listdir(SCANNED), ["0"])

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

    def read(self, raw, ext, words, picture_of=None):
        with tempfile.TemporaryFile() as f, mock.patch.multiple(ocr, words=words, picture_of=picture_of):   # weakened: the two the phone app sets
            f.write(raw)
            f.flush()
            return ocr.read_handed(None, handed.Handed(f.fileno(), 0, len(raw), f"document.{ext}"), ext)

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
        self.assertEqual(self.read(JPEG, "jpg", None), {"state": "off"})

    def test_a_long_one_is_read_as_far_as_a_servers(self):
        long = pdfdoc.from_jpegs([(page(100 + n), 0) for n in range(ocr.MAX_PAGES + 2)])
        got = self.read(long, "pdf", lambda p: f"page number {p.width}")
        self.assertEqual((got["pages"], got["read"], got["capped"]), (ocr.MAX_PAGES + 2, ocr.MAX_PAGES, "pages"))
        with mock.patch.object(ocr, "MAX_SECONDS", 0):   # weakened: nobody waits five minutes here
            self.assertEqual(self.read(long, "pdf", lambda p: "never")["capped"], "time")

    def test_one_that_kills_its_reader(self):
        """Three times, then it's done with, and the next is read."""
        pid = new_profile()
        docs, asked = brought(pid, {"Older.jpg": page(501), "Deadly.jpg": page(502)}), []

        def words(picture):
            asked.append(picture.width)
            if picture.width == 502:
                raise RuntimeError("as if it died")
            return "these words are fine"
        with reading(words):
            until(lambda: (text(docs["Older"]) or {}).get("state") == "found")
        self.assertEqual(asked, [502, 502, 502, 501])
        self.assertEqual((text(docs["Deadly"])["state"], text(docs["Deadly"])["why"]), ("failed", "error"))

    def test_with_nothing_to_read_with_none_is_given_up(self):
        pid = new_profile()
        doc = brought(pid, {"Photo.jpg": page(1)})["Photo"]
        for start, words in ((None, None), (reader.in_thread, None), (mock.Mock(side_effect=OSError), None)):
            for _ in range(4):
                phone_words._stuck = False
                with reading(words, start=start):
                    until(lambda: phone_words._stuck)
                    self.assertIsNone(said(pid))
        self.assertEqual((text(doc)["state"], text(doc)["tries"]), ("reading", 0))
        with reading(lambda p: "read at last"):
            until(lambda: text(doc)["state"] == "found")

    def test_how_many_wait(self):
        pid, go = new_profile(), threading.Event()
        self.addCleanup(go.set)
        docs = brought(pid, {"One.jpg": page(1), "Two.jpg": page(2), "Three.jpg": page(3)})
        self.assertIsNone(said(pid))   # paused

        def words(picture):
            until(lambda: picture.width == 3 or go.is_set())
            return "two words"
        with reading(words):
            until(lambda: text(docs["Three"]) and text(docs["Three"])["state"] == "found")
            self.assertEqual(said(pid), "Reading the words in 2 documents")
            self.assertIsNone(said(new_profile()))
            go.set()
            until(lambda: said(pid) is None)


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
        until(lambda: text(self.doc)["state"] == "found")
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

    def test_from_the_first_moment_a_file_is_added_to_its_last(self):
        with reading(self.slow):
            self.being_read()
            with sandbox.named(("once", "a key")):
                until(lambda: not sandbox._reading)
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
            until(lambda: not sandbox._reading and text(self.doc)["tries"] == 0)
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
            self.assertEqual((text(self.doc)["state"], text(self.doc)["tries"]), ("reading", 0))

    def test_undone_while_its_read(self):
        with reading(self.slow):
            self.being_read()
            iid = rows("SELECT import_id FROM documents WHERE id=?", self.doc)[0]["import_id"]
            self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/imports/{iid}/undo").status_code, 200)
            self.slow.go.set()
            until(lambda: not sandbox._reading)
        self.assertEqual((text(self.doc), kept(self.pid)), ([], NOTHING))


class Untrusted(Forgetful):
    GOOD = {"state": "found", "source": "ocr", "text": "two words\nhere", "pages": 1, "read": 1, "capped": None}

    def test_only_what_a_reading_says(self):
        for got in (self.GOOD, {"state": "none", "pages": None, "read": None, "capped": None}, {"state": "failed", "why": "time"},
                    {**self.GOOD, "text": "x" * ocr.MAX_CHARS}):
            self.assertEqual(phone_words._sound(got), got)
        bad = [None, [], "found", {}, {"state": "read"}, {"state": ["found"]}, {**self.GOOD, "more": 1}, {**self.GOOD, "source": "server"}, {**self.GOOD, "source": None},
               {"state": "failed", "why": "Your password, please"}, {"state": "failed"}, {"state": "none", "text": "x"}, {"state": "none", "why": "time"},
               *({**self.GOOD, "text": t} for t in (None, "", 5, "x" * (ocr.MAX_CHARS + 1), "a\0b", "a\x1b[2J", "a\x85b", "a\ud800b")),
               *({**self.GOOD, "pages": n} for n in (-1, True, 1.5, "1", 10**9)), {**self.GOOD, "read": 21}, {**self.GOOD, "capped": "words"}]
        for got in bad:
            with self.subTest(str(got)[:80]), self.assertRaises(ValueError):
                phone_words._sound(got)

    def test_refused_and_nothing_of_it_kept(self):
        """What a reader that was taken over says, through the pipe: a made-up state, 10 MB of text, a message."""
        def saying(kind, body):
            def start(job_fd, files_fd):
                r, w = os.pipe()

                def talk():
                    with contextlib.suppress(BrokenPipeError), os.fdopen(w, "wb") as out:
                        out.write(reader.HEAD.pack(1, reader.UP) + reader.HEAD.pack(1 + len(body), kind) + body)
                threading.Thread(target=talk, daemon=True).start()
                return r, lambda: None
            return start
        answers = [(reader.RESULT, reader.encode({"state": "diagnosed", "text": "gout"})), (reader.RESULT, reader.encode({**self.GOOD, "text": "x" * 10**7})),
                   (reader.MESSAGE, reader.encode("hello")), (reader.PIECE, b"hello"), (reader.REFUSED, b"")]
        for kind, body in answers:
            with self.subTest(body[:30]):
                doc = brought(new_profile(), {"Photo.jpg": page(1)})["Photo"]
                with reading(None, start=saying(kind, body)):
                    until(lambda: text(doc) and text(doc)["state"] == "failed")
                self.assertEqual({k: text(doc)[k] for k in ("why", "source", "pages", "body", "tries")},
                                 {"why": "error", "source": None, "pages": None, "body": None, "tries": 3})


if __name__ == "__main__":
    unittest.main(verbosity=1)
