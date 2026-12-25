#!/usr/bin/env python3
"""A photo, a picture or a PDF that holds no records, kept as a document in the phone app (server/phone_keep.py): its import
waits with "keep" in its review, and nothing is lost until it's kept or dismissed.

- What's offered: a photo, a picture, a PDF with no results, of an unknown layout or with a password, and several; nothing else.
- Kept: one document and one import each, with its title and day, found by its words, undone whole; or photos joined as pages.
- All or nothing: kept twice, the app ended before Keep, a full phone, a profile removed meanwhile, a file that can't be kept.
- What the reader says is checked, and none of the file is parsed anywhere else.

Fictional data only.

  python3 tests/test_phone_keep.py
"""
import contextlib, datetime, errno, io, logging, os, tempfile, unittest
from unittest import mock

import test_phone_mode as mode   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import TMP, inside

import pypdf   # noqa: E402

from server import clock, crypto, db as dbm, doc_add, journal_photos, ocr, pdfdoc, phone_add, phone_keep, phone_words, reader, sandbox   # noqa: E402
import test_phone_words as words   # noqa: E402
from test_phone_words import JPEG, NOTHING, PNG, kept, layered, listed, page, reading, text, until   # noqa: E402

PLAIN = os.path.join(TMP, "temporary")
ADDING = os.path.join(PLAIN, "adding")
CSV = b"Date,Test,Result,Unit,Range\n2025-04-01,Ferritin,41,ng/mL,20-200\n"
LETTER = layered("Dear Rosalind, your appointment went well. zinnwaldite")
UNKNOWN = layered("Willowbrook Laboratory   Collected 05/01/2025   Glucose   91 mg/dL   70-99")
FULL = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
WAITS = {"documents": 0, "imports": 0, "events": 0, "edits": 0, "doc_catalog": 0}


def setUpModule():
    os.makedirs(PLAIN)
    tempfile.tempdir = PLAIN
    logging.getLogger("sanguity").setLevel(logging.CRITICAL)   # failures are expected here
    mode.setUpModule()
    phone_words.pause()


def tearDownModule():
    mode.tearDownModule()
    tempfile.tempdir = None


def locked(raw):
    w = pypdf.PdfWriter(clone_from=io.BytesIO(raw))
    w.encrypt("fictional")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def new_profile():
    return inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]


def sent(pid, files):
    """files ([(name, bytes)]) picked and added: the import's id, once it's been read."""
    os.makedirs(ADDING, exist_ok=True)
    for n, (_, raw) in enumerate(files):
        with open(os.path.join(ADDING, str(n)), "wb") as f:
            f.write(raw)
    r = inside("POST", f"/api/profiles/{pid}/phone/add", {"names": [n for n, _ in files]})
    assert r.status_code == 202, r.body
    jid = r.json()["id"]
    until(lambda: inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["state"] not in ("queued", "running"), seconds=60)
    return jid


def review(pid, jid):
    return inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()


def keep(pid, jid, title=None, day=None, one=False, once=None):
    return inside("POST", f"/api/profiles/{pid}/jobs/{jid}/keep", {"title": title, "day": day, "one": one}, {"x-sanguity-once": once} if once else None)


def undo(pid, iid):
    return inside("POST", f"/api/profiles/{pid}/imports/{iid}/undo")


class Keeping(unittest.TestCase):
    def setUp(self):
        sandbox.reader = reader.in_thread
        self.addCleanup(setattr, sandbox, "reader", None)

    def waits(self, pid, jid):
        """Nothing of it is kept, and its files are still there to keep."""
        got = kept(pid)
        self.assertEqual({k: got[k] for k in WAITS}, WAITS)
        self.assertGreater(got["files"], 0)
        self.assertEqual(got["notes"], [])
        self.assertIsNotNone(review(pid, jid)["keep"])


class Offered(Keeping):
    def test_a_file_that_holds_no_records(self):
        for name, raw, pictures in (("Letter from the clinic.jpg", JPEG, 1), ("letter.png", PNG, 0), ("letter.pdf", LETTER, 0), ("labs.pdf", UNKNOWN, 0), ("locked.pdf", locked(LETTER), 0)):
            with self.subTest(name):
                pid = new_profile()
                jid = sent(pid, [(name, raw)])
                r = review(pid, jid)
                self.assertEqual((r["state"], r["keep"], r["said"], r["can_add"], r["button"], r["import"]),
                                 ("review", {"n": 1, "pictures": pictures, "title": name.rsplit(".", 1)[0]},
                                  "Sanguity can't read results out of this file. You can keep it as a document.", False, None, None))
                self.assertFalse([n for n in r["notes"] if "Nothing was saved" in n["said"] or "server" in n["said"]], r)
                self.waits(pid, jid)
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 409)
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/review", {"answers": {"a": "b"}}).status_code, 400)

    def test_several(self):
        pid = new_profile()
        jid = sent(pid, [("b.jpg", page(301)), ("a.jpg", page(302)), ("c.pdf", LETTER)])
        r = review(pid, jid)
        self.assertEqual((r["keep"], r["said"]), ({"n": 3, "pictures": 2, "title": "b"}, "Sanguity can't read results out of these files. You can keep them as documents."))

    def test_nothing_else(self):
        pid = new_profile()
        jid = sent(pid, [("notes.txt", b"nothing of note")])
        r = review(pid, jid)
        self.assertEqual((r["state"], r["keep"]), ("failed", None))
        self.assertIn("Nothing was saved", r["said"])
        self.assertEqual(kept(pid)["files"], 0)
        r = review(pid, sent(pid, [("notes.txt", b"nothing of note"), ("letter.jpg", JPEG)]))
        self.assertEqual((r["state"], r["keep"]), ("failed", None))
        self.assertIn("Add a photo or a PDF again by itself to keep it as a document. Nothing was saved.", r["said"])
        self.assertEqual(kept(pid)["files"], 0)

    def test_beside_a_file_that_was_read(self):
        pid = new_profile()
        jid = sent(pid, [("labs.csv", CSV), ("letter.jpg", JPEG)])
        r = review(pid, jid)
        self.assertEqual((r["state"], r["keep"], r["can_add"]), ("review", None, True))
        self.assertIn({"open": True, "said": "Not read in this import: “letter.jpg”. Add it again by itself to keep it as a document.", "read": False, "unread": True}, r["notes"])
        self.assertEqual(sum("letter.jpg" in n["said"] for n in r["notes"]), 1, r["notes"])
        self.assertEqual(keep(pid, jid).status_code, 409)

    def test_dismissed(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/discard").status_code, 200)
        self.assertEqual(kept(pid), NOTHING)
        self.assertEqual((review(pid, jid)["state"], review(pid, jid)["keep"]), ("nothing", None))
        self.assertEqual(keep(pid, jid).status_code, 409)


class Kept(Keeping):
    def test_kept_and_undone(self):
        for name, raw in (("Letter from the clinic.jpg", JPEG), ("letter.png", PNG), ("letter.pdf", LETTER)):
            with self.subTest(name):
                pid = new_profile()
                jid = sent(pid, [(name, raw)])
                r = keep(pid, jid, "Results 5/3, Dr. Ana Pérez", "2026-03-05")
                self.assertEqual(r.status_code, 201, r.body)
                got = r.json()
                self.assertEqual((set(got), len(got["docs"]), got["docs"][0]["title"], got["docs"][0]["import"]),
                                 ({"docs", "import", "said"}, 1, "Results 5/3, Dr. Ana Pérez", got["import"]))
                self.assertEqual([(x["id"], x["title"], x["day"]) for x in listed(pid)], [(got["docs"][0]["doc"], "Results 5/3, Dr. Ana Pérez", "2026-03-05")])
                now = review(pid, jid)
                self.assertEqual((now["state"], now["headline"], now["import"], now["keep"]), ("saved", "1 document kept", got["import"], None))
                self.assertEqual((kept(pid)["documents"], kept(pid)["imports"], len(inside("GET", f"/api/profiles/{pid}/imports").json()["imports"])), (1, 1, 1))
                self.assertEqual(undo(pid, got["import"]).status_code, 200)
                self.assertEqual(kept(pid), {**NOTHING, "doc_catalog": kept(pid)["doc_catalog"], "edits": kept(pid)["edits"]})
                self.assertEqual(listed(pid), [])

    def test_the_overview_counts_it_once(self):
        pid = new_profile()
        said = lambda: inside("GET", f"/api/profiles/{pid}/phone/overview").json()["headline"]   # noqa: E731
        jid = sent(pid, [("letter.pdf", LETTER)])
        keep(pid, jid)
        self.assertEqual((said(), review(pid, jid)["headline"]), ("1 document so far", "1 document kept"))
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/timeline").json()["counts"]["all"], 1)
        keep(pid, sent(pid, [("letter.png", PNG)]))
        self.assertEqual(said(), "2 documents so far")

    def test_as_its_file_is_called_and_today(self):
        pid = new_profile()
        got = keep(pid, sent(pid, [("Letter from the clinic.jpg", JPEG)])).json()
        self.assertEqual([(x["title"], x["day"]) for x in listed(pid)], [("Letter from the clinic", clock.today().isoformat())])
        self.assertEqual(got["said"], "“Letter from the clinic” is kept in Documents.")

    def test_its_words_are_found(self):
        pid = new_profile()
        photo, pdf = (keep(pid, sent(pid, [f])).json()["docs"][0]["doc"] for f in (("photo.jpg", page(301)), ("letter.pdf", LETTER)))
        sandbox.reader = None
        with reading(words.by_width({301: "tourmaline was found here"})):
            until(lambda: words.state(photo) == words.state(pdf) == "found")
        self.assertEqual([[x["id"] for x in listed(pid, q)] for q in ("tourmaline", "zinnwaldite")], [[photo], [pdf]])

    def test_photos_as_the_pages_of_one(self):
        pid = new_profile()
        jid = sent(pid, [("b.jpg", page(301)), ("a.jpg", journal_photos.strip(page(302))[0]), ("c.jpg", page(303))])
        got = keep(pid, jid, "Discharge letter", one=True).json()
        self.assertEqual([d["title"] for d in got["docs"]], ["Discharge letter"])
        sandbox.reader = None
        with reading(words.by_width({301: "one", 302: "two", 303: "three"})):
            until(lambda: words.state(got["docs"][0]["doc"]) == "found")
        self.assertEqual((text(got["docs"][0]["doc"])["pages"], text(got["docs"][0]["doc"])["body"]), (3, "one\n\ntwo\n\nthree"))

    def test_several_each_their_own(self):
        pid = new_profile()
        jid = sent(pid, [("b.jpg", page(301)), ("a.png", PNG), ("c.pdf", LETTER), ("again.jpg", page(301))])
        got = keep(pid, jid, "Not for so many").json()
        self.assertEqual([d["title"] for d in got["docs"]], ["b", "a", "c"])
        self.assertEqual(got["said"], "3 documents are kept in Documents. “again.jpg” is the same file as “b.jpg”, so it's kept once.")
        self.assertEqual(len({d["import"] for d in got["docs"]}), 3)
        self.assertEqual(undo(pid, got["docs"][1]["import"]).status_code, 200)
        self.assertEqual({x["title"] for x in listed(pid)}, {"b", "c"})

    def test_photos_joined_beside_a_pdf(self):
        pid = new_profile()
        jid = sent(pid, [("a.pdf", LETTER), ("b.jpg", page(301)), ("c.jpg", page(302))])
        got = keep(pid, jid, one=True).json()
        self.assertEqual([d["title"] for d in got["docs"]], ["a", "b"])

    def test_kept_twice(self):
        pid = new_profile()
        first = keep(pid, sent(pid, [("letter.jpg", JPEG)]), "Letter from the clinic").json()
        jid = sent(pid, [("same.jpg", JPEG)])
        before = kept(pid)
        r = keep(pid, jid)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "“same.jpg” is here already, as “Letter from the clinic”. Nothing was saved."))
        self.assertEqual(kept(pid), before)
        self.assertIsNotNone(review(pid, jid)["keep"])
        both = sent(pid, [("same.jpg", JPEG), ("other.pdf", LETTER)])
        got = keep(pid, both).json()
        self.assertEqual(([d["title"] for d in got["docs"]], got["said"]), (["other"], "“other” is kept in Documents. “same.jpg” is here already, as “Letter from the clinic”."))
        self.assertNotEqual(got["import"], first["import"])

    def test_pressed_twice(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        a, b, c = keep(pid, jid, once="k" * 20), keep(pid, jid, once="k" * 20), keep(pid, jid)
        self.assertEqual((a.status_code, b.status_code, a.json(), c.status_code), (201, 201, b.json(), 409))
        self.assertEqual(kept(pid)["documents"], 1)


class Named(Keeping):
    """What was added goes by what it is now: one document's present title, before its undo and after."""

    def renamed(self, pid, title):
        with contextlib.closing(dbm.connect()) as db:
            event, = db.execute("SELECT id FROM events WHERE profile_id=?", (pid,)).fetchone()
        r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": event, "title": title})
        self.assertLess(r.status_code, 300, r.body)

    def entry(self, pid):
        e, = inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]
        return e

    def test_a_scan(self):
        pid = new_profile()
        words.leave(page(301))
        iid = words.scan(pid, "Letter from the clinic").json()["import"]
        said = lambda e: (e["name"], e["file"], e["title"], e["label"])   # noqa: E731
        self.assertEqual(said(self.entry(pid)), ("Letter from the clinic", None, "Letter from the clinic", "Scanned page"))
        self.renamed(pid, "Cardiology letter")
        self.assertEqual(said(self.entry(pid)), ("Cardiology letter", None, "Cardiology letter", "Scanned page"))
        gone = undo(pid, iid).json()
        self.assertEqual((gone["state"], said(gone)), ("undone", ("Cardiology letter", None, "Cardiology letter", "Scanned page")))
        self.assertEqual(said(self.entry(pid)), said(gone))

    def test_one_kept_from_a_file(self):
        pid = new_profile()
        iid = keep(pid, sent(pid, [("IMG_2041.jpg", JPEG)]), "Letter from the clinic").json()["import"]
        said = lambda e: (e["name"], e["file"], e["title"])   # noqa: E731
        self.assertEqual(said(self.entry(pid)), ("Kept from a file", "Letter from the clinic", "Letter from the clinic"))
        self.renamed(pid, "Cardiology letter")
        self.assertEqual(said(self.entry(pid)), ("Kept from a file", "Cardiology letter", "Cardiology letter"))
        self.assertEqual(said(undo(pid, iid).json()), said(self.entry(pid)))
        self.assertEqual(self.entry(pid)["title"], "Cardiology letter")

    def test_one_thats_hidden(self):
        """Its title can't be told: by its file's name, or as a scan."""
        for scanned in (True, False):
            pid = new_profile()
            if scanned:
                words.leave(page(301))
                words.scan(pid, "Letter")
            else:
                keep(pid, sent(pid, [("IMG_2041.jpg", JPEG)]), "Letter")
            with contextlib.closing(dbm.connect()) as db:
                event, = db.execute("SELECT id FROM events WHERE profile_id=?", (pid,)).fetchone()
            self.assertLess(inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": event}).status_code, 300)
            e = self.entry(pid)
            self.assertEqual((e["name"], e["file"], e["title"]), (None, None, None) if scanned else ("Kept from a file", "IMG_2041.jpg", None))


class NotRead(Keeping):
    """That a file wasn't read is said before all else, before it's added and after; what was added isn't called by it."""

    def test_in_the_readers_own_words(self):
        """A file of an export that's damaged: "unread" too, and first, before it's added and once it's saved."""
        with open(os.path.join(mode.ROOT, "tests", "fixtures", "importers", "fhir", "bundle", "patient-everything.json"), "rb") as f:
            whole = f.read()
        pid = new_profile()
        jid = sent(pid, [("a.json", whole), ("half.json", whole[:len(whole) // 2])])
        r = review(pid, jid)
        self.assertEqual((r["state"], [(n["open"], n["read"], "half.json" in n["said"]) for n in r["notes"] if n.get("unread")]), ("review", [(True, True, True)]), r["notes"])
        self.assertTrue(r["notes"][0].get("unread"))
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 200)
        until(lambda: review(pid, jid)["state"] == "saved")
        self.assertEqual(review(pid, jid)["notes"][0], r["notes"][0])

    def test_two_kinds_and_a_note(self):
        with open(os.path.join(mode.ROOT, "tests", "fixtures", "importers", "ccda", "maple-grove-ccd", "maple-grove-ccd.xml"), "rb") as f:
            summary_ = f.read()
        pid = new_profile()
        jid = sent(pid, [("My labs.csv", CSV), ("A summary.xml", summary_), ("notes.txt", b"a note"), ("letter.jpg", JPEG)])
        r = review(pid, jid)
        self.assertEqual((r["state"], r["title"]), ("review", "Health summary"))
        want = [("Not read in this import: “letter.jpg”. Add it again by itself to keep it as a document.", True),
                ("Not read in this import: My labs.csv. Sanguity reads one kind of file at a time: add it again by itself.", True),
                ("Not read in this import: “notes.txt”. Sanguity couldn't tell what it is.", True)]
        self.assertEqual([(n["said"], n["open"]) for n in r["notes"]][:3], want)
        self.assertEqual({n["said"] for n in r["notes"] if n.get("unread")}, {w for w, _ in want})
        self.assertEqual([sum(name in n["said"] for n in r["notes"]) for name in ("letter.jpg", "My labs", "notes.txt")], [1, 1, 1], r["notes"])
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["title"], "A summary.xml")
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 200)
        until(lambda: review(pid, jid)["state"] == "saved")
        after = review(pid, jid)["notes"]
        self.assertEqual([(n["said"], n["open"]) for n in after][:3], want)
        self.assertEqual({n["said"] for n in after if n.get("unread")}, {w for w, _ in want})
        e, = inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]
        self.assertEqual(e["file"], "A summary.xml")

    def test_all_of_it_read(self):
        pid = new_profile()
        jid = sent(pid, [("b.csv", CSV), ("a.csv", CSV.replace(b"41", b"42").replace(b"04-01", b"04-02"))])
        self.assertEqual((inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["title"], [n for n in review(pid, jid)["notes"] if "Not read" in n["said"]]), ("b.csv and 1 more", []))


class Refused(Keeping):
    def test_what_cant_be_kept(self):
        for name, raw, said in (("locked.pdf", locked(LETTER), "password"), ("cut.pdf", b"%PDF-1.4\nnothing", "Nothing was saved"), ("cut.png", PNG[:40], "Nothing was saved"),
                                ("cut.jpg", b"\xff\xd8\xff\xe0" + b"fictional" * 20, "Nothing was saved")):
            with self.subTest(name):
                pid = new_profile()
                jid = sent(pid, [(name, raw), ("fine.png", PNG)])
                r = keep(pid, jid)
                self.assertEqual(r.status_code, 400, r.body)
                self.assertIn(said, r.json()["detail"])
                self.assertTrue(r.json()["detail"].endswith("Nothing was saved."), r.json())
                self.waits(pid, jid)

    def test_what_was_asked(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        ahead = (clock.today() + datetime.timedelta(9)).isoformat()
        at = f"/api/profiles/{pid}/jobs/{jid}/keep"
        for body in ({"title": 5}, {"title": "x" * (doc_add.TITLE_MAX + 1)}, {"day": 5}, {"day": "2026-02-30"}, {"day": ahead}, {"one": "yes"}, {"one": None}):
            with self.subTest(body):
                r = inside("POST", at, body)
                self.assertEqual(r.status_code, 400, r.body)
                self.assertNotIn("xxx", r.json()["detail"])
        self.waits(pid, jid)
        self.assertEqual(inside("POST", at).status_code, 201)

    def test_the_app_ended_before_keep(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        with words.ended():
            pass
        self.waits(pid, jid)
        self.assertEqual(keep(pid, jid).status_code, 201)

    def test_ended_while_keeping(self):
        """What a keeping cut off left goes at the next start, and its import waits as it did."""
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        before = kept(pid)
        with mock.patch.object(phone_keep, "_stored", side_effect=SystemExit), mock.patch.object(phone_add, "_drop"):   # weakened: nothing is cleared, as when the app is ended there
            with self.assertRaises(BaseException):
                db = dbm.connect()
                self.addCleanup(db.close)
                phone_keep.keep(db, pid, jid, db.execute("SELECT * FROM users").fetchone())
        self.assertGreater(kept(pid)["files"], before["files"])
        with words.ended():
            pass
        self.assertEqual(kept(pid), before)
        self.assertEqual(keep(pid, jid).status_code, 201)

    def test_a_full_phone(self):
        for what in ("free", "sealing", "database"):
            with self.subTest(what):
                pid = new_profile()
                jid = sent(pid, [("letter.jpg", JPEG)])
                before = kept(pid)
                stop = {"free": mock.patch.object(phone_add, "_free", return_value=100), "sealing": mock.patch.object(doc_add, "_written", side_effect=FULL),
                        "database": mock.patch.object(phone_keep, "_stored", side_effect=FULL)}[what]   # weakened: a phone with no room at each step
                with stop:
                    r = keep(pid, jid)
                self.assertEqual((r.status_code, r.json()["detail"]), (507, phone_keep.FULL_SAID))
                self.assertEqual(kept(pid), before)
                self.assertEqual(keep(pid, jid).status_code, 201)

    def test_its_profile_removed_meanwhile(self):
        for module, step in ((phone_keep, "_checked"), (doc_add, "_written")):
            with self.subTest(step):
                pid, real = new_profile(), getattr(module, step)
                jid = sent(pid, [("letter.jpg", JPEG)])
                answers = []

                def gone(*a):
                    if not answers:
                        answers.append(inside("DELETE", f"/api/profiles/{pid}", {"confirm_name": "Rosalind Fictional"}).status_code)
                    return real(*a)
                with mock.patch.object(module, step, gone):   # weakened: the real step, its profile removed as it starts
                    r = keep(pid, jid)
                self.assertEqual((answers, r.status_code), ([200], 404), r.body)
                self.assertEqual({k: v for k, v in kept(pid).items() if k != "edits"}, {k: v for k, v in NOTHING.items() if k != "edits"})

    def test_whose_it_is(self):
        pid, other = new_profile(), new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        self.assertEqual(keep(other, jid).status_code, 404)
        self.assertEqual(mode.client.post(f"/api/profiles/{pid}/jobs/{jid}/keep", json={}).status_code, 404)   # (not in the app's own process)
        self.waits(pid, jid)


class Checked(Keeping):
    """What the reader says is checked; none of a file is parsed outside it."""

    def test_answers_that_arent_a_readers(self):
        pdf = pdfdoc.from_jpegs([(JPEG, 0)])
        for what, said in (("nothing", []), ("another kind", [["png"], PNG]), ("bytes of another", [["jpg"], PNG]), ("too many", [["jpg"], JPEG, ["jpg"], JPEG]),
                           ("too much", [["jpg"], JPEG + b"x" * 100]), ("no bytes", [["jpg"]]), ("bytes first", [JPEG]), ("a pdf", [["pages"], pdf]),
                           ("words of no kind", [["no", 200]]), ("a number", [5]), ("words after", [["jpg"], JPEG, [{}, 400]])):
            with self.subTest(what):
                pid = new_profile()
                jid = sent(pid, [("letter.jpg", JPEG)])

                def crafted(target, *a, on_message=None, **k):
                    for x in said:
                        on_message(x)
                with mock.patch.object(sandbox, "run", crafted):   # weakened: a reader taken over by what it read
                    r = keep(pid, jid)
                self.assertEqual(r.status_code, 400, r.body)
                self.waits(pid, jid)

    def test_parsed_in_the_reader_alone(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG), ("b.jpg", page(301)), ("c.pdf", LETTER)])
        no = AssertionError("parsed in the app's own process")
        real = sandbox.run

        def run(target, *a, **k):
            with mock.patch.multiple(doc_add, _check=was[0]), mock.patch.multiple(ocr, counting=was[1]), mock.patch.multiple(pdfdoc, from_jpegs=was[2]):   # weakened: as they were, for the reader
                return real(target, *a, **k)
        was = doc_add._check, ocr.counting, pdfdoc.from_jpegs
        with mock.patch.object(doc_add, "_check", side_effect=no), mock.patch.object(ocr, "counting", side_effect=no), \
                mock.patch.object(pdfdoc, "from_jpegs", side_effect=no), mock.patch.object(sandbox, "run", run):   # weakened: only what the reader is asked may parse
            r = keep(pid, jid, one=True)
        self.assertEqual(r.status_code, 201, r.body)

    def test_metadata_goes(self):
        pid = new_profile()
        marked = JPEG[:2] + b"\xff\xe1\x00\x20Exif\x00\x00" + b"somewhere-secret-24chars"[:24] + JPEG[2:]
        jid = sent(pid, [("letter.jpg", marked)])
        self.assertEqual(keep(pid, jid).status_code, 201)
        base = os.path.join(TMP, "profiles", str(pid))
        raws = [crypto.read_file(os.path.join(top, n)) for top, _, names in os.walk(base) for n in names]
        self.assertTrue(raws)
        self.assertFalse([r for r in raws if b"somewhere-secret" in r])


if __name__ == "__main__":
    unittest.main()
