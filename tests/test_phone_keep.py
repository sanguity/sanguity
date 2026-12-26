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
import contextlib, datetime, errno, io, logging, os, tempfile, unittest, zipfile
from unittest import mock

import test_phone_mode as mode   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import TMP, inside

import pypdf   # noqa: E402

from server import clock, crypto, db as dbm, doc_add, export, importers, jobs, journal_photos, ocr, pdfdoc, phone_add, phone_keep, phone_words, reader, sandbox, uploads   # noqa: E402
import test_phone_words as words   # noqa: E402
from test_phone_words import JPEG, NOTHING, PNG, kept, layered, listed, page, reading, text, until   # noqa: E402

PLAIN = os.path.join(TMP, "temporary")
ADDING = os.path.join(PLAIN, "adding")
LABS = {n: open(os.path.join(mode.ROOT, "tests", "fixtures", "importers", "pdf-labs", n, f"{n}-report.pdf"), "rb").read() for n in ("quest", "labcorp")}
CSV = b"Date,Test,Result,Unit,Range\n2025-04-01,Ferritin,41,ng/mL,20-200\n"
CCD = open(os.path.join(mode.ROOT, "tests", "fixtures", "importers", "ccda", "maple-grove-ccd", "maple-grove-ccd.xml"), "rb").read()
LETTER = layered("Dear Rosalind, your appointment went well. zinnwaldite")
UNKNOWN = layered("Willowbrook Laboratory   Collected 05/01/2025   Glucose   91 mg/dL   70-99")
MARKED = JPEG[:2] + b"\xff\xe1\x00\x20Exif\x00\x00" + b"somewhere-secret-24chars" + JPEG[2:]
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
    until(lambda: jid not in jobs._ips)   # (the files of one that ends go after its state says so)
    return jid


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, raw in files:
            z.writestr(n, raw)
    return out.getvalue()


def high(w, h):
    """A JPEG that says it's so wide and high."""
    raw = page(w)
    at = raw.index(b"\xff\xc0")
    return raw[:at + 5] + h.to_bytes(2, "big") + raw[at + 7:]


def exported(pid):
    """The names of the added files in its export, as they were picked."""
    with contextlib.closing(dbm.connect()) as db, zipfile.ZipFile(io.BytesIO(b"".join(export.stream(export.plan(db, pid), "phone")))) as z:
        assert not any(b"somewhere-secret" in z.read(n) for n in z.namelist())
        return sorted(n.split("/", 2)[2] for n in z.namelist() if n.startswith("uploads/"))


def review(pid, jid):
    return inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()


def add_all(pid, files):
    """The files' records added: the review once they're saved."""
    jid = sent(pid, files)
    assert inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": review(pid, jid)["mark"]}).status_code == 200
    until(lambda: review(pid, jid)["state"] == "saved")
    return review(pid, jid)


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


class Reports(Keeping):
    """A lab report's PDF beside pictures and other PDFs is read, as it is by itself; the others are said to be left."""

    def test_beside_pictures(self):
        alone = review(pid := new_profile(), sent(pid, [("quest.pdf", LABS["quest"])]))
        self.assertEqual(alone["headline"], "28 new records")
        both = review(pid := new_profile(), sent(pid, [("quest.pdf", LABS["quest"]), ("labcorp.pdf", LABS["labcorp"])]))
        for files, like, left, title in (
                ([("letter.jpg", JPEG), ("quest.pdf", LABS["quest"])], alone, ["letter.jpg"], "quest.pdf"),
                ([("quest.pdf", LABS["quest"]), ("a.jpg", JPEG), ("labcorp.pdf", LABS["labcorp"]), ("b.png", PNG)], both, ["a.jpg", "b.png"], "quest.pdf and 1 more"),
                ([("labs.zip", zipped([("quest.pdf", LABS["quest"])])), ("letter.jpg", JPEG)], alone, ["letter.jpg"], "labs.zip"),
                ([("a.pdf", LETTER), ("b.pdf", LETTER + b"\n"), ("c.pdf", UNKNOWN), ("quest.pdf", LABS["quest"]), ("letter.jpg", JPEG)], alone, ["a.pdf", "b.pdf", "c.pdf", "letter.jpg"], "quest.pdf"),
                ([("quest.pdf", LABS["quest"]), ("letter.pdf", LETTER)], alone, ["letter.pdf"], "quest.pdf")):
            with self.subTest([n for n, _ in files]):
                pid = new_profile()
                jid = sent(pid, files)
                r = review(pid, jid)
                self.assertEqual((r["state"], r["keep"], r["headline"], r["groups"]), ("review", None, like["headline"], like["groups"]), r)
                first = [n for n in r["notes"] if n.get("unread")]
                self.assertEqual(len(first), 1, first)
                self.assertIn("as a document", first[0]["said"])
                for n in left:
                    self.assertIn(n, first[0]["said"])
                self.assertEqual(inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["title"], title)
                if r["can_add"]:   # (the two labs name a test alike, which is asked first)
                    self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 200)
                    until(lambda: review(pid, jid)["state"] == "saved")

    def test_a_picture_in_its_zip(self):
        pid = new_profile()
        r = review(pid, sent(pid, [("visit.zip", zipped([("quest.pdf", LABS["quest"]), ("photo.jpg", JPEG), ("style.css", b"p {}"), (".DS_Store", b"x")]))]))
        self.assertEqual(r["headline"], "28 new records")
        said = " ".join(n["said"] for n in r["notes"] if n.get("unread"))
        self.assertIn("“photo.jpg”", said)
        self.assertIn("by itself to keep it as a document", said)
        self.assertNotIn("DS_Store", said)


    def unread(self, files):
        """The notes of what wasn't read in files, their count of new records, the import's title and the files its profile's export holds of them, while it waits."""
        pid = new_profile()
        jid = sent(pid, files)
        r = review(pid, jid)
        self.assertEqual(r["state"], "review", r)
        notes = [n for n in r["notes"] if n.get("unread")]
        self.assertTrue(all(n["open"] for n in notes), notes)
        waiting = exported(pid)
        if r["can_add"]:
            self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/add", {"mark": r["mark"]}).status_code, 200)
            until(lambda: review(pid, jid)["state"] == "saved")
            self.assertEqual([n["said"] for n in review(pid, jid)["notes"] if n.get("unread")], [n["said"] for n in notes])
            self.assertEqual(exported(pid), waiting)
        return [n["said"] for n in notes], r["headline"], inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["title"], waiting

    def test_whoever_read_the_zip(self):
        """What's in a zip and wasn't read is named, once each, with what can be done with it; what's no data of it isn't exported."""
        by_itself = "Not read in this import: {}, from a zip. Add it by itself to {}."
        read, keep_ = "have it read", "keep it as a document"
        strange = "Not read in this import: {}. Sanguity couldn't tell what it is."
        for files, own, want in (
                ([("labs.csv", CSV), ("quest.pdf", LABS["quest"])], "labs.csv", [by_itself.format("“quest.pdf”", read)]),
                ([("ccd.xml", CCD), ("quest.pdf", LABS["quest"]), ("photo.jpg", MARKED)], "ccd.xml", [by_itself.format("“quest.pdf”", read), by_itself.format("“photo.jpg”", keep_)]),
                ([("labs.csv", CSV), ("photo.jpg", MARKED), ("a.docx", b"PK made up"), (".DS_Store", b"x"), ("__MACOSX/._a.docx", b"x")], "labs.csv", [by_itself.format("“photo.jpg”", keep_), strange.format("“a.docx”")]),
                ([("labs.csv", CSV), ("ccd.xml", CCD)], "ccd.xml", [by_itself.format("“labs.csv”", read)]),
                ([("labs.csv", CSV), ("letter.pdf", LETTER), ("anim.gif", b"GIF89a"), ("locked.pdf", locked(LETTER)), ("cut.png", PNG[:40])], "labs.csv",
                 [by_itself.format("“letter.pdf”", keep_), strange.format("“anim.gif”"), "Not read in this import: “locked.pdf” is protected by a password, so it can't be added: save a copy without the password and add that.",
                  "Not read in this import: “cut.png” is damaged or isn't a whole picture, so it can't be added."]),
                ([("quest.pdf", LABS["quest"]), ("labs.csv", CSV), ("in.zip", zipped([("a.csv", CSV)]))], "labs.csv", [by_itself.format("“quest.pdf”", read), "in.zip is a zip inside a zip, so it wasn't opened: add it by itself if it holds records."])):
            with self.subTest([n for n, _ in files]):
                got, _, title, out = self.unread([("v.zip", zipped(files))])
                self.assertEqual((sorted(got), title, out), (sorted(want), "v.zip", sorted({own, *(n for n, _ in files if n.endswith((".csv", ".xml", ".zip", ".DS_Store")))})))
        many = [("labs.csv", CSV), *((f"photo {i}.jpg", page(300 + i)) for i in range(8)), *((f"letter {i}.docx", b"PK") for i in range(7))]
        got = self.unread([("v.zip", zipped(many))])[0]
        self.assertEqual([(len([n for n, _ in many if f"“{n}”" in x]), " and 3 more" in x, " and 2 more" in x) for x in got], [(5, True, False), (5, False, True)], got)

    def test_a_portals_export(self):
        """Its papers that weren't added are named; its own data files aren't."""
        at = os.path.join(mode.ROOT, "tests", "fixtures", "importers", "carespace", "full")
        its = [(os.path.relpath(os.path.join(d, n), at), open(os.path.join(d, n), "rb").read()) for d, _, names in os.walk(at) for n in names]
        got = self.unread([("export.zip", zipped([*its, ("documents/photo.jpg", JPEG)]))])
        self.assertEqual(sorted(got[0]), ["Not read in this import: “notes.txt”. Sanguity couldn't tell what it is.", "Not read in this import: “photo.jpg”, from a zip. Add it by itself to keep it as a document."])
        self.assertEqual(len(got[3]), len(its) - 1)

    def test_a_portals_zip_around_a_summary(self):
        """What the standard puts around a health summary isn't something left unread; a picture there is."""
        its = [("README.TXT", b"Open INDEX.HTM"), ("INDEX.HTM", b"<p>x</p>"), ("IHE_XDM/SUBSET01/DOC0001.XML", CCD), ("IHE_XDM/SUBSET01/METADATA.XML", b"<x/>"), ("IHE_XDM/SUBSET01/STYLE.XSL", b"<x/>")]
        self.assertEqual(self.unread([("summary.zip", zipped(its))])[0], [])
        self.assertEqual(self.unread([("summary.zip", zipped([*its, ("IHE_XDM/SUBSET01/scan.jpg", JPEG)]))])[0], ["Not read in this import: “scan.jpg”, from a zip. Add it by itself to keep it as a document."])

    def test_a_zip_beside_a_file(self):
        """A zip that would be read by itself, or kept, is told to be added so."""
        again = "Not read in this import: v.zip. Sanguity reads one kind of file at a time: add it again by itself."
        for its, want in (([("quest.pdf", LABS["quest"]), ("photo.jpg", MARKED)], again),
                          ([("photo.jpg", JPEG), ("letter.pdf", LETTER)], "Not read in this import: “v.zip”. Add it again by itself to keep what's in it as documents."),
                          ([("a.docx", b"PK"), ("b.gif", b"GIF89a")], "Not read in this import: “v.zip”. Sanguity couldn't tell what it is.")):
            with self.subTest(want):
                got, new, title, out = self.unread([("v.zip", zipped(its)), ("labs.csv", CSV)])
                self.assertEqual((got, new, title, out), ([want], "1 new record", "labs.csv", ["labs.csv"]))
        got = self.unread([("v.zip", zipped([("photo.jpg", JPEG), ("a.docx", b"PK")])), ("labs.csv", CSV)])[0]
        self.assertEqual(sorted(got), ["Not read in this import: “a.docx”. Sanguity couldn't tell what it is.", "Not read in this import: “photo.jpg”, from a zip. Add it by itself to keep it as a document."])

    def test_its_own_reason_alone(self):
        """A report that can't be read, or is there twice, and a damaged picture, aren't also said to be something to keep."""
        rest = [("locked.pdf", locked(LETTER)), ("bad.pdf", b"%PDF-1.4 made up"), ("again.pdf", LABS["quest"]), ("cut.png", PNG[:40]), ("in.zip", zipped([("a.csv", CSV)]))]
        for files in ([("quest.pdf", LABS["quest"]), *rest[:-1]], [("v.zip", zipped([("quest.pdf", LABS["quest"]), *rest]))]):
            with self.subTest(files[0][0]):
                pid = new_profile()
                notes = [n["said"] for n in review(pid, sent(pid, files))["notes"]]
                for n, why in (("locked.pdf", "password"), ("bad.pdf", "damaged"), ("again.pdf", "was read once"), ("cut.png", "damaged"), *([("in.zip", "inside a zip")] if len(files) == 1 else [])):
                    said = [x for x in notes if n in x]
                    self.assertEqual((len(said), why in said[0], "as a document" in said[0]), (1, True, False), notes)

    def test_up_to_five_by_name(self):
        got = self.unread([("quest.pdf", LABS["quest"]), *((f"photo {i}.jpg", page(300 + i)) for i in range(7))])[0]
        self.assertEqual(got, ["Not read in this import: “photo 0.jpg”, “photo 1.jpg”, “photo 2.jpg”, “photo 3.jpg”, “photo 4.jpg” and 2 more. Add each again by itself to keep it as a document."])
        got = self.unread([("quest.pdf", LABS["quest"]), *((f"locked {i}.pdf", locked(LETTER + b"\n" * i)) for i in range(7))])[0]
        self.assertEqual(([sum(f"locked {i}.pdf" in x for x in got) for i in range(7)], got[-1]), ([1] * 5 + [0] * 2, "Not read in this import: 2 more files."))

    def test_what_isnt_read_isnt_exported(self):
        """Neither while its import waits nor after."""
        _, _, _, out = self.unread([("labs.csv", CSV), ("photo.jpg", MARKED), ("letter.docx", b"PK")])
        self.assertEqual(out, ["labs.csv"])


class Offered(Keeping):
    def test_a_limit_is_said(self):
        """What can't be kept isn't offered: which limit it's past is said."""
        with mock.patch.object(ocr, "MAX_BYTES", 1 << 20):   # weakened: so that a small file is past it
            big = [("big.jpg", JPEG + b"\0" * (1 << 20))]
            for files, want in (([("wide.jpg", high(12000, 9000))], "“wide.jpg” is too large a picture (more than 60 million pixels)"),
                                (big, "“big.jpg” is too big"), ([("a.jpg", page(301)), *big], "“big.jpg” is too big"),
                                ([(f"{n}.jpg", page(300 + n)) for n in range(101)], "At most 100 files")):
                with self.subTest(want):
                    pid = new_profile()
                    r = review(pid, sent(pid, files))
                    self.assertEqual((r["state"], r["keep"]), ("failed", None), r)
                    self.assertIn(want, r["said"])
                    self.assertTrue(r["said"].endswith("Nothing was saved."), r["said"])
                    self.assertNotIn("couldn't tell", r["said"])
                    self.assertEqual(kept(pid)["files"], 0)
            pid = new_profile()
            r = review(pid, sent(pid, [("labs.csv", CSV), ("wide.jpg", high(12000, 9000)), *big]))
            said = [n["said"] for n in r["notes"] if n.get("unread")]
            self.assertEqual((r["state"], len(said)), ("review", 2), r["notes"])
            for x, name, why in zip(sorted(said), ("“big.jpg”", "“wide.jpg”"), ("too big", "60 million pixels")):
                self.assertTrue(name in x and why in x and "Add it again" not in x, x)

    def test_a_scanned_pdf_names_no_button_of_the_pages(self):
        with open(os.path.join(mode.ROOT, "tests", "fixtures", "importers", "pdf-labs", "scanned.pdf"), "rb") as f:
            r = review(pid := new_profile(), sent(pid, [("scan.pdf", f.read())]))
        self.assertIsNotNone(r["keep"])
        note, = r["notes"]
        self.assertIn("no text in it", note["said"])
        for x in ("Read lab results from this", "Upload files", "yet"):
            self.assertNotIn(x, note["said"])

    def test_what_waits_isnt_exported(self):
        """Its file is as it came, with where the photo was taken: only what's kept, without that, goes out."""
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", MARKED)])

        def out():
            with contextlib.closing(dbm.connect()) as db, zipfile.ZipFile(io.BytesIO(b"".join(export.stream(export.plan(db, pid), "phone")))) as z:
                return {n: z.read(n) for n in z.namelist()}
        self.assertEqual([n for n in out() if n.startswith(("uploads/", "documents/"))], [])
        self.assertEqual(keep(pid, jid).status_code, 201)
        got = out()
        self.assertEqual(len([n for n in got if n.startswith("documents/")]), 1)
        self.assertFalse([n for n, raw in got.items() if b"somewhere-secret" in raw])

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

    def test_a_day_alone_has_no_time(self):
        """Its record on the Timeline says the day that was given, and no time, which nobody gave; whether one, several or a scan's."""
        pid = new_profile()
        keep(pid, sent(pid, [("letter.jpg", JPEG)]), "Letter", "2026-03-11")
        keep(pid, sent(pid, [("a.jpg", page(301)), ("b.jpg", page(302))]), "Pages", "2026-03-10", one=True)
        keep(pid, sent(pid, [("c.png", PNG), ("d.pdf", LETTER)]), None, "2024-02-29")
        words.leave(page(303))
        r = words.scan(pid, "Scan", "2026-03-12")
        self.assertEqual(r.status_code, 201, r.body)
        months = inside("GET", f"/api/profiles/{pid}/phone/timeline").json()["groups"]
        said = [inside("GET", f"/api/profiles/{pid}/phone/records/{x['id']}").json() for m in months for x in m["rows"]]
        self.assertEqual([(x["title"], x["day"], x["at"]) for x in said],
                         [("Scan", "2026-03-12", None), ("Letter", "2026-03-11", None), ("Pages", "2026-03-10", None), ("c", "2024-02-29", None), ("d", "2024-02-29", None)])
        self.assertEqual({x["title"]: x["day"] for x in listed(pid)}, {x["title"]: x["day"] for x in said})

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

    def test_what_no_importer_reads(self):
        """Each file picked that wasn't read is named, whatever it's called, and the import by none of them."""
        with open(os.path.join(mode.ROOT, "tests", "fixtures", "importers", "ccda", "maple-grove-ccd", "maple-grove-ccd.xml"), "rb") as f:
            ccd = f.read()
        for more in ([("letter.docx", b"PK made up")], [("anim.jpg", b"GIF89a made up")], [("a.heic", b"x"), ("b.html", b"<p>x</p>"), ("c.xls", b"x"), ("d.tif", b"x"), ("e.webp", b"x"), ("f.docx", b"x"), ("g.rtf", b"x")],
                     [("only pictures.zip", zipped([("a.gif", b"x"), ("b.gif", b"y")]))]):
            for own in (("labs.csv", CSV), ("ccd.xml", ccd)):
                with self.subTest((own[0], more[0][0])):
                    pid = new_profile()
                    jid = sent(pid, [*more, (".DS_Store", b"x"), own])
                    r = review(pid, jid)
                    self.assertEqual(r["state"], "review", r)
                    said, = [n["said"] for n in r["notes"] if n.get("unread")]
                    for n, _ in more[:5]:
                        self.assertIn(f"“{n}”", said)
                    self.assertEqual(" and 2 more" in said, len(more) == 7, said)
                    self.assertNotIn("DS_Store", said)
                    self.assertEqual(inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["title"], own[0])

    def test_those_not_looked_into(self):
        pid = new_profile()
        jid = sent(pid, [*((f"letter {i}.pdf", LETTER + b"\n" * i) for i in range(1, 9)), ("labs.csv", CSV)])
        r = review(pid, jid)
        notes = [n["said"] for n in r["notes"] if n.get("unread")]
        self.assertEqual(len(notes), 2, notes)
        for i in (6, 7, 8):
            self.assertIn(f"“letter {i}.pdf”", notes[1])
        self.assertNotIn("Some files weren't checked", " ".join(notes))
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()["title"], "labs.csv")

    def test_named_where_nothing_is_added(self):
        """Also where what was read holds nothing."""
        pid = new_profile()
        self.assertEqual(add_all(pid, [("labs.csv", CSV)])["state"], "saved")
        r = review(pid, sent(pid, [("labs.csv", CSV), ("letter.docx", b"PK made up")]))
        self.assertIn("letter.docx", " ".join([r["said"] or "", *(n["said"] for n in r["notes"])]), r)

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
        for name, raw, said in (("locked.pdf", locked(LETTER), "password"), ("cut.pdf", b"%PDF-1.4\nnothing", "Nothing was saved")):
            with self.subTest(name):
                pid = new_profile()
                jid = sent(pid, [(name, raw), ("fine.png", PNG)])
                r = keep(pid, jid)
                self.assertEqual(r.status_code, 400, r.body)
                self.assertIn(said, r.json()["detail"])
                self.assertTrue(r.json()["detail"].endswith("Nothing was saved."), r.json())
                self.waits(pid, jid)

    def test_a_damaged_picture_isnt_offered(self):
        for name, raw in (("cut.png", PNG[:40]), ("cut.jpg", b"\xff\xd8\xff\xe0" + b"fictional" * 20)):
            with self.subTest(name):
                pid = new_profile()
                r = review(pid, sent(pid, [(name, raw), ("fine.png", PNG)]))
                self.assertEqual((r["state"], r["keep"], r["said"]), ("failed", None,
                                 f"“{name}” is damaged or isn't a whole picture, so it can't be added. Add the others again without it to keep them as documents. Nothing was saved."))
                self.assertEqual(kept(pid)["files"], 0)

    def test_the_reader_dies_of_a_picture(self):
        """Nothing is known of it then: it can be kept, or keeping says why not."""
        with mock.patch.object(phone_keep, "looking", side_effect=RuntimeError):   # weakened: as a reader that dies of a picture
            pid = new_profile()
            self.assertIsNotNone(review(pid, sent(pid, [("letter.jpg", JPEG)]))["keep"])

    def test_the_readers_own_refusal(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", JPEG)])
        with mock.patch.object(doc_add, "_check", lambda *a: importers.run({})):   # weakened: a refusal in the app's words of another kind than doc_add's
            r = keep(pid, jid)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "There was nothing in these files. Nothing was saved."))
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
                stop = {"free": mock.patch.object(phone_add, "_free", return_value=100), "sealing": mock.patch.object(doc_add, "_written", side_effect=FULL),   # weakened: a phone with no room, before it and as it writes
                        "database": mock.patch.object(phone_keep, "_stored", side_effect=FULL)}[what]   # weakened: a phone with no room at each step
                with stop:
                    r = keep(pid, jid)
                self.assertEqual((r.status_code, r.json()["detail"]), (507, phone_keep.FULL_SAID))
                self.assertEqual(kept(pid), before)
                self.assertEqual(keep(pid, jid).status_code, 201)

    def test_its_copy_here_is_damaged(self):
        """One changed byte of a file that waits, a file that's gone, the list of them: said, with what to do; it waits still, and can be thrown away."""
        for what in ("changed", "gone", "list"):
            with self.subTest(what):
                pid = new_profile()
                jid = sent(pid, [("letter.jpg", JPEG)])
                with contextlib.closing(dbm.connect()) as db, db:
                    (up,), = db.execute("SELECT upload_id FROM jobs WHERE id=?", (jid,)).fetchall()
                    at = os.path.join(uploads.folder(pid, up), uploads.ready_entries(db, pid, up)[0]["f"])
                    if what == "list":
                        db.execute("UPDATE uploads SET manifest=? WHERE id=?", (crypto.FIELD + "AAAA", up))
                if what == "changed":
                    with open(at, "r+b") as f:
                        f.seek(-9, 2)
                        byte = f.read(1)
                        f.seek(-9, 2)
                        f.write(bytes([byte[0] ^ 1]))
                elif what == "gone":
                    os.remove(at)
                for _ in range(2):
                    r = keep(pid, jid)
                    self.assertEqual((r.status_code, r.json()["detail"]), (400, "This phone's copy of what you picked is damaged, so nothing was saved. Add it again from where you have it."))
                self.assertEqual(kept(pid)["documents"], 0)
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{jid}/discard").status_code, 200)

    def test_something_else_is_damaged(self):
        """A photo that's whole isn't called damaged for a record that is: that's said as anywhere else, and the photo waits."""
        pid = new_profile()
        add_all(pid, [("labs.csv", CSV)])
        jid = sent(pid, [("letter.jpg", JPEG)])
        with contextlib.closing(dbm.connect()) as db, db:
            db.execute("UPDATE results SET body=? WHERE profile_id=?", (crypto.FIELD + "AAAA", pid))
        before = kept(pid)
        r = keep(pid, jid)
        self.assertEqual((r.status_code, kept(pid)), (409, before), r.body)
        self.assertIn("can't be read, so", r.json()["detail"])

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
        with (mock.patch.object(doc_add, "_check", side_effect=no), mock.patch.object(ocr, "counting", side_effect=no),   # weakened: the app's own process may not parse
              mock.patch.object(pdfdoc, "from_jpegs", side_effect=no), mock.patch.object(sandbox, "run", run)):   # weakened: only what the reader is asked may parse
            r = keep(pid, jid, one=True)
        self.assertEqual(r.status_code, 201, r.body)

    def test_metadata_goes(self):
        pid = new_profile()
        jid = sent(pid, [("letter.jpg", MARKED)])
        self.assertEqual(keep(pid, jid).status_code, 201)
        base = os.path.join(TMP, "profiles", str(pid))
        raws = [crypto.read_file(os.path.join(top, n)) for top, _, names in os.walk(base) for n in names]
        self.assertTrue(raws)
        self.assertFalse([r for r in raws if b"somewhere-secret" in r])


if __name__ == "__main__":
    unittest.main()
