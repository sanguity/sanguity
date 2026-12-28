#!/usr/bin/env python3
"""Documents linked to records and records to documents (documents 3b, #1766): a record named by a reference and a
keyed hash of it (doccat.rec_hash), a person's link made and taken off, a link the import made hidden and shown again
(doc_links), and every document's links worked out with the records and listed. Fictional data only.

  python3 tests/test_doc_links.py
"""
import contextlib, io, json, os, sys, tempfile, time, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-doc-links-test-")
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

from server import accounts, atrest, config, costplan, crypto, db as dbm, doccat, documents, edits, followups, history, journal  # noqa: E402
from server import appeals, doc_add, export, main, medications, ocr, pdfdoc, profiles as prof, rec_requests, records, share_links, sync, uploads  # noqa: E402

db = None


def setUpModule():
    global db
    # weakened: the text-recognition worker isn't started; these tests read no document's text
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    db = dbm.connect()


def tearDownModule():
    db.close()
    setUpModule.ctx.__exit__(None, None, None)


ROBIN = {}
DAY = "2026-10-14"


def robin():
    if not ROBIN:
        ROBIN["id"] = accounts.create(db, "robin", password="harbour lantern pebble crow")[0]
        ROBIN["username"] = "robin"
    return ROBIN


def dataset(folder, events, files, details=None):
    """A folder as an import reads it: data.json with the events, each of the first len(files) holding its file
    (details of type "file"), and details: more of them by event id (a visit holding a file too, a result)."""
    os.makedirs(folder, exist_ok=True)
    for name, data in files.items():
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    det = {str(e["id"]): {"type": "file", "url": n} for e, n in zip(events, files)}
    det.update({str(k): v for k, v in (details or {}).items()})
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"events": events, "details": det, "labs": [], "costs": []}, f)
    return folder


def served(pid):
    return json.loads(records.served(db, pid))


def by_key(pid, key):
    return next(e for e in served(pid)["events"] if e.get("key") == key)


class Rows(unittest.TestCase):
    """Task 1: references (ref_of), their keyed hash (rec_hash), and a link's rows (link, unlink, link_rows)."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=ROBIN["id"])
        # two scanned documents from a FHIR server (DocumentReference), as test_doc_catalog's Catalog, and a visit
        cls.folder = dataset(os.path.join(TMP, "rows-set"),
                             [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Advance directive",
                               "key": "fhir:DocumentReference/ad-1"},
                              {"id": 2, "t": DAY + "T10:00:00", "k": "document", "title": "Form attached",
                               "key": "fhir:DocumentReference/fa-1"},
                              {"id": 3, "t": DAY + "T08:00:00", "k": "visit", "title": "Dental visit",
                               "key": "fhir:Encounter/v-1"}],
                             {"directive.pdf": b"%PDF-1.4 a fictional directive", "form.pdf": b"%PDF-1.4 a fictional form"})
        prof.import_dataset(db, cls.pid, cls.folder)
        cls.other = prof.create_profile(db, "Sam (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            cls.fu = followups.add(db, cls.pid, ROBIN, {"text": "Book a cleaning", "done": False, "due": "2026-11-14"})
            cls.jid = journal.add(db, cls.pid, ROBIN, {"kind": "note", "t": DAY, "title": "Jaw sore", "note": ""})
            cls.other_fu = followups.add(db, cls.other, ROBIN, {"text": "Call the clinic", "done": False, "due": "2026-11-14"})
            # a change to a medication of the records (not one of the person's own)
            cls.records_med_change = medications._save(db, cls.pid, ROBIN, {"key": "rx:amoxicillin", "hidden": True})
            cls.own_med = medications.add_own(db, cls.pid, ROBIN, {"name": "Ibuprofen", "start": DAY})
        cls.visit_id = by_key(cls.pid, "fhir:Encounter/v-1")["id"]
        cls.doc_key = "fhir:DocumentReference/ad-1"

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    def test_rec_hash_is_keyed_and_canonical(self):
        a = doccat.rec_hash(db, {"type": "event", "key": "fhir:Encounter/v-1"})
        self.assertEqual(a, doccat.rec_hash(db, {"key": "fhir:Encounter/v-1", "type": "event"}))   # key order
        self.assertEqual(len(a), 32)
        self.assertNotEqual(a, records.key_hashes(db, ["fhir:Encounter/v-1"])["fhir:Encounter/v-1"])   # never a record key's hash
        self.assertNotEqual(a, doccat.rec_hash(db, {"type": "followup", "id": 1}))
        self.assertEqual(doccat.canon({"type": "followup", "id": 1}), '{"id":1,"type":"followup"}')
        self.assertTrue(doccat.canon({"type": "event", "key": "fhir:Encounter/v-1"}).startswith("{"),
                        "a canonical JSON starts with {, which a source key doesn't")

    def test_ref_of(self):
        self.assertEqual(doccat.ref_of(db, self.pid, {"type": "event", "id": self.visit_id}), {"type": "event", "key": "fhir:Encounter/v-1"})
        self.assertEqual(doccat.ref_of(db, self.pid, {"type": "followup", "id": self.fu}), {"type": "followup", "id": self.fu})
        self.assertEqual(doccat.ref_of(db, self.pid, {"type": "journal", "id": self.jid}), {"type": "journal", "id": self.jid})
        self.assertEqual(doccat.ref_of(db, self.pid, {"type": "med", "id": self.own_med}), {"type": "med", "id": self.own_med})
        for bad, said in (({"type": "event", "id": 999999}, doccat.NO_REC), ({"type": "followup", "id": self.other_fu}, doccat.NO_REC),
                          ({"type": "nothing", "id": 1}, "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own, a journal entry or an appeal."),  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
                          ({"type": "med", "id": self.records_med_change}, doccat.NO_REC)):   # a change to a record's medication isn't one of your own
            with self.assertRaises(doccat.CatalogError) as r:
                doccat.ref_of(db, self.pid, bad)
            self.assertEqual(str(r.exception), said)
        for bad in ({"type": "bill", "id": 1}, {"type": "plan", "id": 1}, {"type": "request", "id": 1}):   # none in this profile
            with self.assertRaises(doccat.NotFound):
                doccat.ref_of(db, self.pid, bad)
        types = "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own, a journal entry or an appeal."  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
        for bad in (None, [], {"type": "followup"}, {"type": "followup", "id": "1"}, {"type": "followup", "id": True},
                    {"type": "followup", "id": 0}, {"type": "followup", "id": -3}, {"type": "followup", "id": 2 ** 63},
                    {"type": "event", "key": "fhir:Encounter/v-1"}, {"type": ["event"], "id": 1}):
            with self.assertRaises(doccat.CatalogError) as r:
                doccat.ref_of(db, self.pid, bad)
            self.assertEqual(str(r.exception), types, bad)
            self.assertNotIsInstance(r.exception, doccat.NotFound)

    def test_link_and_unlink_a_persons(self):
        with dbm.transaction(db):
            h = doccat.link(db, self.pid, self.doc_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
        self.assertEqual(h, doccat.rec_hash(db, {"type": "followup", "id": self.fu}))
        row = db.execute("SELECT body, state, doc_hash, rec_hash, created_by FROM doc_links WHERE profile_id=?", (self.pid,)).fetchone()
        self.assertEqual((row["state"], row["doc_hash"]), ("linked", doccat.key_hash(db, self.doc_key)))
        self.assertEqual((row["rec_hash"], row["created_by"]), (h, ROBIN["id"]))
        self.assertTrue(row["body"].startswith(crypto.FIELD)); self.assertNotIn("Encounter", row["body"])
        self.assertNotIn("DocumentReference", row["body"])
        self.assertEqual([(r["state"], r["doc"], r["rec"], r["rec_hash"]) for r in doccat.link_rows(db, self.pid)],
                         [("linked", self.doc_key, {"type": "followup", "id": self.fu}, h)])
        self.assertEqual(len(doccat.link_rows(db, self.pid, doccat.key_hash(db, self.doc_key))), 1)
        self.assertEqual(doccat.link_rows(db, self.pid, doccat.key_hash(db, "fhir:DocumentReference/fa-1")), [])
        with self.assertRaises(doccat.LinkConflict) as r:
            with dbm.transaction(db):
                doccat.link(db, self.pid, self.doc_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
        self.assertEqual(str(r.exception), "That record is linked to this document already.")
        rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
        with dbm.transaction(db):
            self.assertFalse(doccat.unlink(db, self.pid, self.doc_key, h, made=None))
        self.assertGreater(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (self.pid,)).fetchone()[0], 0)
        with self.assertRaises(doccat.NotFound) as r:   # gone already: not one of its links
            with dbm.transaction(db):
                doccat.unlink(db, self.pid, self.doc_key, h, made=None)
        self.assertEqual(str(r.exception), "That link isn't one of this document's.")

    def test_an_import_link_hidden_and_shown_again(self):
        ref = {"type": "event", "key": "fhir:DocumentReference/ad-1"}
        made = {"h": doccat.rec_hash(db, ref), "rec": ref}
        with dbm.transaction(db):
            self.assertTrue(doccat.unlink(db, self.pid, self.doc_key, made["h"], made=made))
        self.assertEqual([r["state"] for r in doccat.link_rows(db, self.pid)], ["unlinked"])
        self.assertEqual(doccat.link_rows(db, self.pid)[0]["rec"], ref)
        with self.assertRaises(doccat.LinkConflict):   # (a person's link to a record the import links already)
            with dbm.transaction(db):
                doccat.link(db, self.pid, "fhir:DocumentReference/fa-1", {"type": "event", "key": "fhir:DocumentReference/fa-1"},
                            ROBIN["id"], made=True)
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.doc_key, ref, ROBIN["id"], made=True)   # Undo: the row goes, the import's link is back
        self.assertEqual(doccat.link_rows(db, self.pid), [])

    def test_a_hidden_link_the_import_no_longer_makes_linked_again(self):
        """(review of Tasks 4-5) Linking a record whose 'unlinked' row hides a link the import no longer makes: the row
        goes and a person's link is written, so the record is linked rather than nothing."""
        ref = {"type": "event", "key": "fhir:Encounter/v-1"}
        h = doccat.rec_hash(db, ref)
        with dbm.transaction(db):
            doccat.unlink(db, self.pid, self.doc_key, h, made={"h": h, "rec": ref})
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.doc_key, ref, ROBIN["id"], made=False)
        self.assertEqual([(r["state"], r["rec_hash"]) for r in doccat.link_rows(db, self.pid)], [("linked", h)])

    def test_unlinking_a_persons_link_the_import_made_too_hides_it(self):
        """(review of Tasks 1-2) A person's 'linked' row whose record the import links as well (linked before the import
        made it): Unlink deletes the row and hides the import's link in the same call, so it doesn't stay listed."""
        ref = {"type": "event", "key": "fhir:DocumentReference/ad-1"}
        h = doccat.rec_hash(db, ref)
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.doc_key, ref, ROBIN["id"], made=False)
        with dbm.transaction(db):
            self.assertTrue(doccat.unlink(db, self.pid, self.doc_key, h, made={"h": h, "rec": ref}))
        self.assertEqual([(r["state"], r["rec_hash"], r["rec"]) for r in doccat.link_rows(db, self.pid)], [("unlinked", h, ref)])
        with dbm.transaction(db):   # its Undo shows the import's link again
            doccat.link(db, self.pid, self.doc_key, ref, ROBIN["id"], made=True)
        self.assertEqual(doccat.link_rows(db, self.pid), [])

    def test_link_or_show(self):
        """(#1904) What link_or_show says: "new" for a person's row written, "here" for one there already (a person's or
        the import's not hidden), nothing written, and "shown" for the import's hidden link shown again."""
        fu = {"type": "followup", "id": self.fu}
        imp = {"type": "event", "key": "fhir:DocumentReference/ad-1"}
        rows = lambda: [(r["state"], r["rec"]) for r in doccat.link_rows(db, self.pid)]
        with dbm.transaction(db):
            self.assertEqual(doccat.link_or_show(db, self.pid, self.doc_key, fu, ROBIN["id"], False), "new")
        self.assertEqual(rows(), [("linked", fu)])
        with dbm.transaction(db):
            self.assertEqual(doccat.link_or_show(db, self.pid, self.doc_key, fu, ROBIN["id"], False), "here")
            self.assertEqual(doccat.link_or_show(db, self.pid, self.doc_key, imp, ROBIN["id"], True), "here")
        self.assertEqual(rows(), [("linked", fu)])
        h = doccat.rec_hash(db, imp)
        with dbm.transaction(db):
            doccat.unlink(db, self.pid, self.doc_key, h, made={"h": h, "rec": imp})
        with dbm.transaction(db):
            self.assertEqual(doccat.link_or_show(db, self.pid, self.doc_key, imp, ROBIN["id"], True), "shown")
        self.assertEqual(rows(), [("linked", fu)])

    def test_status_of(self):
        """(#1904) A link's CatalogError as its HTTP status."""
        self.assertEqual(doccat.status_of(doccat.LinkConflict(doccat.LINKED_ALREADY)), 409)
        self.assertEqual(doccat.status_of(doccat.NotFound(doccat.NO_LINK)), 404)
        self.assertEqual(doccat.status_of(doccat.CatalogError(doccat.REC_WORDS)), 400)
        for bad in ("A" * 32, "0" * 31, None, 5):
            with self.assertRaises(doccat.NotFound):
                doccat.check_rec_hash(bad)
        self.assertIsNone(doccat.check_rec_hash("0f" * 16))

    def test_a_document_or_link_of_nothing(self):
        for key in ("", "  ", None):
            with self.assertRaises(doccat.CatalogError) as r:
                with dbm.transaction(db):
                    doccat.link(db, self.pid, key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
            self.assertEqual(str(r.exception), doccat.NO_SUCH)
            self.assertIsInstance(r.exception, doccat.NotFound, "a document of nothing is 404, raised as one")
        for doc in ("no-such-document", None):
            with self.assertRaises(doccat.NotFound) as r:
                doccat.first_event(db, self.pid, doc)
            self.assertEqual(str(r.exception), doccat.NO_SUCH)
        for h in ("", "zz", "A" * 32, None, 7):
            with self.assertRaises(doccat.NotFound):
                with dbm.transaction(db):
                    doccat.unlink(db, self.pid, self.doc_key, h, made=None)
        ref = {"type": "event", "key": "fhir:DocumentReference/ad-1"}
        with self.assertRaises(doccat.NotFound):   # a made link whose hash isn't the one asked for
            with dbm.transaction(db):
                doccat.unlink(db, self.pid, self.doc_key, "0" * 32, made={"h": doccat.rec_hash(db, ref), "rec": ref})
        self.assertEqual(doccat.link_rows(db, self.pid), [])

    def test_caps(self):
        with mock.patch.object(doccat, "LINKS_MOST", 2):   # weakened: a smaller cap, so a test reaches it in a few links
            with dbm.transaction(db):
                doccat.link(db, self.pid, self.doc_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
                doccat.link(db, self.pid, self.doc_key, {"type": "journal", "id": self.jid}, ROBIN["id"], made=False)
            with self.assertRaises(doccat.CatalogError) as r:
                with dbm.transaction(db):
                    doccat.link(db, self.pid, self.doc_key, {"type": "event", "key": "fhir:Encounter/v-1"}, ROBIN["id"], made=False)
            self.assertEqual(str(r.exception), "A document links to at most 2 records.")
            with dbm.transaction(db):   # another document has room
                doccat.link(db, self.pid, "fhir:DocumentReference/fa-1", {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
        with mock.patch.object(doccat, "PROFILE_LINKS_MOST", 3):   # weakened: a smaller cap, so a test reaches it in a few links
            with self.assertRaises(doccat.CatalogError) as r:
                with dbm.transaction(db):
                    doccat.link(db, self.pid, "fhir:DocumentReference/fa-1", {"type": "journal", "id": self.jid}, ROBIN["id"], made=False)
            self.assertEqual(str(r.exception), "A profile keeps at most 3 links between documents and records.")
            ref = {"type": "event", "key": "fhir:DocumentReference/fa-1"}
            with self.assertRaises(doccat.CatalogError):   # an import's link hidden is a row too: counted
                with dbm.transaction(db):
                    doccat.unlink(db, self.pid, "fhir:DocumentReference/fa-1", doccat.rec_hash(db, ref),
                                  made={"h": doccat.rec_hash(db, ref), "rec": ref})
        self.assertEqual(len(doccat.link_rows(db, self.pid)), 3, "nothing written by a refusal")
        self.assertEqual((doccat.LINKS_MOST, doccat.PROFILE_LINKS_MOST), (200, 20000))

    def test_a_rotation_keeps_the_hashes(self):
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.doc_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
        before = db.execute("SELECT doc_hash, rec_hash, body FROM doc_links WHERE profile_id=?", (self.pid,)).fetchone()
        rows = doccat.link_rows(db, self.pid)
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()
        atrest.seal_everything(db)
        after = db.execute("SELECT doc_hash, rec_hash, body FROM doc_links WHERE profile_id=?", (self.pid,)).fetchone()
        self.assertNotEqual(after["body"], before["body"], "sealed again under the new key")
        self.assertEqual((after["doc_hash"], after["rec_hash"]), (before["doc_hash"], before["rec_hash"]))
        self.assertEqual(doccat.rec_hash(db, {"type": "followup", "id": self.fu}), before["rec_hash"], "the reference still finds it")
        self.assertEqual(doccat.link_rows(db, self.pid), rows)


LETTER, LONE, BILL, REPORT, VISIT = ("fhir:DocumentReference/l-1", "fhir:DocumentReference/s-1", None,
                                     "fhir:DocumentReference/r-1", "fhir:Encounter/v-1")


class Listed(unittest.TestCase):
    """Task 2: every document's links, worked out with the records (the records holding its file, the results read
    from it, a typed bill whose file it is) and the profile's rows applied, listed by documents.listing and never
    served."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=ROBIN["id"])
        events = [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Letter from Dr. Lin", "key": LETTER},
                  {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0100", "key": LONE},
                  {"id": 3, "t": DAY + "T12:00:00", "k": "document", "title": "Dental bill"},   # typed in: no source key
                  {"id": 4, "t": DAY + "T13:00:00", "k": "document", "title": "Lab report scan", "key": REPORT},
                  {"id": 5, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": VISIT}]
        files = {"letter.pdf": b"%PDF-1.4 a fictional letter", "scan.pdf": b"%PDF-1.4 a fictional scan",
                 "bill.pdf": b"%PDF-1.4 a fictional bill", "report.pdf": b"%PDF-1.4 a fictional lab report"}
        folder = os.path.join(TMP, "listed-set")
        dataset(folder, events, files, {5: {"type": "file", "url": "letter.pdf"}})   # the visit holds the letter too
        prof.import_dataset(db, cls.pid, folder)
        report_doc = cls.doc_of(REPORT)
        # the report read again for its results (#1672): a lab day and a result, their details carrying scan.doc
        events += [{"id": 6, "t": DAY + "T07:00:00", "k": "labitem", "title": "Lipid panel", "key": "scan-labs:quest:lipid"},
                   {"id": 7, "t": DAY + "T07:00:00", "k": "lab", "title": "1 result", "key": "scan-labs:labday:" + DAY}]
        dataset(folder, events, files, {5: {"type": "file", "url": "letter.pdf"},
                                        6: {"type": "result", "name": "Lipid panel", "rows": [], "scan": {"doc": report_doc}},
                                        7: {"type": "labday", "ids": [6], "scan": {"doc": report_doc}}})
        prof.import_dataset(db, cls.pid, folder)
        cls.folder = folder
        with dbm.transaction(db):
            cls.fu = followups.add(db, cls.pid, ROBIN, {"text": "Book a cleaning", "done": False, "due": "2026-11-14"})
            bill_key = edits.content_key("document", DAY + "T12:00:00", "Dental bill")
            cls.bill = costplan.save_bill(db, cls.pid, ROBIN, costplan.check_bill(
                {"service": DAY, "provider": "Harbor Dental (fictional)", "amount": 120, "file": bill_key}))

    @classmethod
    def doc_of(cls, key=None, title=None):
        e = next(e for e in served(cls.pid)["events"] if (key and e.get("key") == key) or (title and e.get("title") == title))
        return documents.DOC_URL.search(json.loads(records.details(db, cls.pid, [e["id"]])[0])["details"][str(e["id"])]["url"]).group(1)

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
            db.execute("DELETE FROM edits WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)
        evs = served(self.pid)["events"]
        ids = {e.get("key") or e["title"]: e["id"] for e in evs}
        self.letter_id, self.visit_id, self.result_id = ids[LETTER], ids[VISIT], ids["scan-labs:quest:lipid"]
        self.report_id, self.labday_id = ids[REPORT], ids["scan-labs:labday:" + DAY]
        self.bill_event = ids["Dental bill"]
        self.letter_doc, self.lone_doc, self.report_doc = self.doc_of(LETTER), self.doc_of(LONE), self.doc_of(REPORT)
        self.scan_report_doc = self.report_doc
        self.bill_doc = self.doc_of(title="Dental bill")
        self.letter_key, self.lone_key = LETTER, LONE
        self.bill_doc_key = edits.key_of(doccat.first_event(db, self.pid, self.bill_doc))

    def links(self, doc):
        return {d["doc"]: d["links"] for d in documents.listing(db, self.pid)["docs"]}[doc]

    def test_made_links(self):
        got = self.links(self.letter_doc)
        self.assertEqual([(x["type"], x["id"], x.get("from")) for x in got],
                         [("event", self.letter_id, "import"), ("event", self.visit_id, "import")])
        self.assertEqual(got[0]["h"], doccat.rec_hash(db, {"type": "event", "key": "fhir:DocumentReference/l-1"}))
        self.assertEqual(got[1], {"h": doccat.rec_hash(db, {"type": "event", "key": VISIT}), "type": "event", "id": self.visit_id,
                                  "from": "import"})
        self.assertEqual([(x["type"], x.get("from")) for x in self.links(self.bill_doc)], [("event", "import"), ("bill", "import")])
        self.assertEqual(self.links(self.bill_doc)[1], {"h": doccat.rec_hash(db, {"type": "bill", "id": self.bill}), "type": "bill",
                                                        "id": self.bill, "from": "import"})
        self.assertIn(("event", self.result_id, "import"), {(x["type"], x["id"], x.get("from")) for x in self.links(self.scan_report_doc)})
        # (lead ruling) a scanned report links each result read from it and its lab day, in record order
        self.assertEqual([(x["type"], x["id"], x.get("from")) for x in self.links(self.scan_report_doc)],
                         [("event", self.report_id, "import"), ("event", self.result_id, "import"), ("event", self.labday_id, "import")])
        self.assertEqual(self.links(self.scan_report_doc)[2]["h"], doccat.rec_hash(db, {"type": "event", "key": "scan-labs:labday:" + DAY}))
        self.assertEqual([x["id"] for x in self.links(self.lone_doc)], [by_key(self.pid, LONE)["id"]])

    def test_a_persons_link_and_an_unlinked_one(self):
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.lone_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
            made = self.links(self.letter_doc)[1]
            doccat.unlink(db, self.pid, self.letter_key, made["h"], made={**made, "rec": {"type": "event", "key": "fhir:Encounter/v-1"}})
        self.assertEqual([(x["type"], x["id"]) for x in self.links(self.lone_doc)][-1], ("followup", self.fu))
        self.assertEqual(self.links(self.lone_doc)[-1], {"h": doccat.rec_hash(db, {"type": "followup", "id": self.fu}),
                                                         "type": "followup", "id": self.fu})
        self.assertEqual([x["id"] for x in self.links(self.letter_doc)], [self.letter_id])
        with dbm.transaction(db):   # a person's link to the visit, an event: its served id
            doccat.link(db, self.pid, self.lone_key, {"type": "event", "key": VISIT}, ROBIN["id"], made=False)
        self.assertEqual([(x["type"], x["id"], x.get("from")) for x in self.links(self.lone_doc)][1:],
                         [("followup", self.fu, None), ("event", self.visit_id, None)])

    def test_no_links_still_listed(self):
        for x in self.links(self.lone_doc):
            with dbm.transaction(db):
                doccat.unlink(db, self.pid, self.lone_key, x["h"], made={**x, "rec": {"type": "event", "key": LONE}})
        listed = {d["doc"]: d for d in documents.listing(db, self.pid)["docs"]}
        self.assertIn(self.lone_doc, listed)
        self.assertEqual(listed[self.lone_doc]["links"], [])
        self.assertEqual(len(listed), 4)

    def test_a_repull_keeps_links_and_unlinks(self):
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.lone_key, {"type": "event", "key": VISIT}, ROBIN["id"], made=False)
            made = self.links(self.letter_doc)[1]
            doccat.unlink(db, self.pid, self.letter_key, made["h"], made={**made, "rec": {"type": "event", "key": VISIT}})
        prof.import_dataset(db, self.pid, self.folder)   # the same records pulled again: new event ids, the same keys and files
        visit = by_key(self.pid, VISIT)
        self.assertNotEqual(visit["id"], self.visit_id, "a re-pull gives the visit a new id")
        self.assertEqual([(x["type"], x["id"], x.get("from")) for x in self.links(self.lone_doc)][-1], ("event", visit["id"], None))
        self.assertEqual([x["id"] for x in self.links(self.letter_doc)], [by_key(self.pid, LETTER)["id"]], "still hidden")

    def test_a_renamed_keyless_document_keeps_them(self):
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.bill_doc_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
            edits.add(db, self.pid, ROBIN["id"], "rename", self.bill_event, title="Harbor Dental statement")
            edits.add(db, self.pid, ROBIN["id"], "date", self.bill_event, t="2026-10-20")
            records._bump(db, self.pid)
        e = next(e for e in served(self.pid)["events"] if e["id"] == self.bill_event)
        self.assertEqual((e["title"], e["t"][:10]), ("Harbor Dental statement", "2026-10-20"))   # (#1190)
        self.assertEqual([(x["type"], x["id"]) for x in self.links(self.bill_doc)],
                         [("event", self.bill_event), ("bill", self.bill), ("followup", self.fu)])

    def test_gone_records(self):
        with dbm.transaction(db):
            iid = records.store(db, self.pid, {"events": [{"id": 1, "t": DAY + "T15:00:00", "k": "visit", "title": "Follow-up visit",
                                                           "key": "fhir:Encounter/v-2"}], "details": {}}, "upload", fmt="fhir")
            fu = followups.add(db, self.pid, ROBIN, {"text": "Bring the X-rays", "done": False, "due": "2026-11-20"})
            doccat.link(db, self.pid, self.lone_key, {"type": "event", "key": "fhir:Encounter/v-2"}, ROBIN["id"], made=False)
            doccat.link(db, self.pid, self.lone_key, {"type": "followup", "id": fu}, ROBIN["id"], made=False)
        self.assertEqual([x.get("gone") for x in self.links(self.lone_doc)], [None, None, None])
        history.undo(db, self.pid, iid, ROBIN)
        with dbm.transaction(db):
            db.execute("DELETE FROM followups WHERE id=?", (fu,))   # straight from the table (no hook)
            records._bump(db, self.pid)
        got = self.links(self.lone_doc)
        self.assertEqual(got[1], {"h": doccat.rec_hash(db, {"type": "event", "key": "fhir:Encounter/v-2"}), "type": "event", "gone": True})
        self.assertEqual(got[2], {"h": doccat.rec_hash(db, {"type": "followup", "id": fu}), "type": "followup", "id": fu, "gone": True})

    def test_a_record_hidden_on_the_timeline(self):
        """(#1905) A person's link to a record hidden on the Timeline comes back marked "hidden", not "gone" (it still
        counts as linked), with no id the page could open; shown again, the link is back with its id."""
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.lone_key, {"type": "event", "key": VISIT}, ROBIN["id"], made=False)
            eid, _ = edits.add(db, self.pid, ROBIN["id"], "hide", self.visit_id)
            records._bump(db, self.pid)
        h = doccat.rec_hash(db, {"type": "event", "key": VISIT})
        got = self.links(self.lone_doc)
        self.assertEqual(got[-1], {"h": h, "type": "event", "hidden": True})
        self.assertEqual([x for x in got if x.get("gone")], [], "a hidden record's link isn't gone: it still counts as linked")
        self.assertNotIn(edits.HIDDEN, records.assemble(db, self.pid))
        self.assertNotIn(edits.HIDDEN.encode(), records.served(db, self.pid))
        with dbm.transaction(db):
            edits.remove(db, self.pid, eid)
            records._bump(db, self.pid)
        self.assertEqual(self.links(self.lone_doc)[-1], {"h": h, "type": "event", "id": by_key(self.pid, VISIT)["id"]})

    def test_never_served(self):
        with dbm.transaction(db):
            doccat.link(db, self.pid, self.lone_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
        body = json.loads(records.served(db, self.pid)); page = json.loads(records.page(db, self.pid)[0])
        for d in (body, page):
            self.assertNotIn(doccat.LINKS, d); self.assertNotIn("docLinks", d)
            self.assertFalse(any("links" in e for e in d["events"]))
        self.assertNotIn(doccat.LINKS, records.assemble(db, self.pid))
        self.assertNotIn(doccat.LINKS, records.assemble(db, self.pid, raw=True))
        self.assertEqual(records._entry(db, self.pid)["doc_links"][self.lone_doc][-1]["type"], "followup")
        self.assertNotIn(b"_docLinks", records.served(db, self.pid))
        self.assertNotIn(doccat.MADE, records.assemble(db, self.pid))
        self.assertNotIn(doccat.MADE.encode(), records.served(db, self.pid))
        for d in documents.listing(db, self.pid)["docs"]:
            self.assertNotIn("made", d)

    def test_made_kept_before_unlinks(self):
        """(review of Tasks 4-5) Each document's made links' hashes, hidden ones included, kept with the listing."""
        h = self.links(self.letter_doc)[1]["h"]
        with dbm.transaction(db):
            doccat.unlink(db, self.pid, self.letter_key, h, made={"h": h, "rec": {"type": "event", "key": VISIT}})
        x = records.document_list(db, self.pid)[1][self.letter_doc]
        self.assertNotIn(h, {l["h"] for l in x["links"]})
        self.assertIn(h, x["made"])

    def test_a_profile_with_no_document(self):
        pid = prof.create_profile(db, "Kim (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            followups.add(db, pid, ROBIN, {"text": "Call back", "done": False, "due": "2026-11-14"})
        with mock.patch.object(records, "key_hashes", side_effect=AssertionError("no keyed hash")):   # weakened: a spy, a listing with no links works out no keyed hash
            self.assertEqual(documents.listing(db, pid)["docs"], [])
            self.assertNotIn(doccat.LINKS, json.loads(records.served(db, pid)))


H = {"X-Sanguity": "1"}
PW = "harbour lantern pebble crow"
ROLES = {"robin": "owner", "eddie": "editor", "vera": "viewer", "stan": None}
NO_LINK = "That link isn't one of this document's."


class Routes(unittest.TestCase):
    """Task 3: POST …/documents/{doc}/links and DELETE …/links/{rec_hash}: an editor's, another profile's ids 404 in
    words, each the other's Undo, `made` worked out on the server, logged as a count."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.uid = {"robin": ROBIN["id"]}
        for n in ("eddie", "vera", "stan"):
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=PW)[0]
        cls.pid = prof.create_profile(db, "Ash (fictional)", owner_id=cls.uid["robin"])
        for n, role in ROLES.items():
            if role and role != "owner":
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        events = [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Letter from Dr. Lin", "key": LETTER},
                  {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0100", "key": LONE},
                  {"id": 3, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": VISIT}]
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "routes-set"), events,
                                                  {"letter.pdf": b"%PDF-1.4 a fictional letter", "scan.pdf": b"%PDF-1.4 a fictional scan"},
                                                  {3: {"type": "file", "url": "letter.pdf"}}))
        # stan's own profile: a document, its record and a follow-up of another profile than Ash's
        cls.stan_pid = prof.create_profile(db, "Stan (fictional)", owner_id=cls.uid["stan"])
        prof.import_dataset(db, cls.stan_pid, dataset(os.path.join(TMP, "stan-set"),
                            [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Stan's letter", "key": LETTER}],
                            {"stan.pdf": b"%PDF-1.4 a fictional letter of stan's"}))
        with dbm.transaction(db):
            cls.fu = followups.add(db, cls.pid, ROBIN, {"text": "Book a cleaning", "done": False, "due": "2026-11-14"})
            cls.stan_fu = followups.add(db, cls.stan_pid, {"id": cls.uid["stan"], "username": "stan"},
                                        {"text": "Call the clinic", "done": False, "due": "2026-11-14"})
        cls.c = {}
        for n in ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c

    def setUp(self):
        with dbm.transaction(db):
            for pid in (self.pid, self.stan_pid):
                db.execute("DELETE FROM doc_links WHERE profile_id=?", (pid,))
                db.execute("DELETE FROM activity WHERE profile_id=?", (pid,))
                records._bump(db, pid)
        listed = {d["events"][0]: d["doc"] for d in documents.listing(db, self.pid)["docs"]}
        self.letter_id, self.lone_id, self.visit_id = (by_key(self.pid, k)["id"] for k in (LETTER, LONE, VISIT))
        self.letter_doc, self.lone_doc = listed[self.letter_id], listed[self.lone_id]
        (self.stan_doc,) = (d["doc"] for d in documents.listing(db, self.stan_pid)["docs"])
        self.stan_event = by_key(self.stan_pid, LETTER)["id"]

    def req(self, who, method, url, body=None):
        c = self.c[who] if who else TestClient(main.app)
        return c.request(method, url, headers=H, **({"json": body} if body is not None else {}))

    def url(self, doc, h=None):
        return f"/api/profiles/{self.pid}/documents/{doc}/links" + (f"/{h}" if h else "")

    def activity(self):
        return [json.loads(crypto.dec(r["detail"])) for r in
                db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='documents' ORDER BY id", (self.pid,))]

    def rows(self, pid=None):
        return db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (pid or self.pid,)).fetchone()[0]

    def links(self, doc, who="robin"):
        return {d["doc"]: d["links"] for d in self.req(who, "GET", f"/api/profiles/{self.pid}/documents").json()["docs"]}[doc]

    def test_roles(self):
        url = self.url(self.lone_doc)
        body = {"rec": {"type": "event", "id": self.visit_id}}
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.req(who, "POST", url, body).status_code, want, who)
        self.assertEqual(self.rows(), 0)
        r = self.req("eddie", "POST", url, body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIn("records", r.json())
        self.assertEqual([(x["type"], x["id"], x.get("from")) for x in r.json()["links"]],
                         [("event", self.lone_id, "import"), ("event", self.visit_id, None)])
        h = r.json()["links"][-1]["h"]
        self.assertEqual(h, doccat.rec_hash(db, {"type": "event", "key": VISIT}))
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.req(who, "DELETE", f"{url}/{h}").status_code, want, who)
        r = self.req("eddie", "DELETE", f"{url}/{h}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["id"] for x in r.json()["links"]], [self.lone_id])
        self.assertEqual(self.activity(), [{"change": "link", "count": 1}, {"change": "unlink", "count": 1}])
        self.assertEqual(self.req("robin", "POST", url, {"rec": {"type": "followup", "id": self.fu}}).status_code, 201, "an owner too")

    def test_foreign_ids_are_404(self):
        with dbm.transaction(db):   # a row of stan's profile, its rec_hash known
            stan_h = doccat.link(db, self.stan_pid, LETTER, {"type": "followup", "id": self.stan_fu}, self.uid["stan"], made=False)
        for who in ("robin", "eddie"):
            for url, method, body, said in (
                    (self.url(self.stan_doc), "POST", {"rec": {"type": "followup", "id": self.fu}}, doccat.NO_SUCH),
                    (self.url(self.lone_doc), "POST", {"rec": {"type": "followup", "id": self.stan_fu}}, doccat.NO_REC),
                    (self.url(self.lone_doc), "POST", {"rec": {"type": "event", "id": self.stan_event}}, doccat.NO_REC),
                    (self.url(self.lone_doc), "POST", {"rec": {"type": "journal", "id": 2 ** 40}}, doccat.NO_REC),
                    (self.url(self.letter_doc, stan_h), "DELETE", None, NO_LINK),
                    (self.url(self.stan_doc, stan_h), "DELETE", None, doccat.NO_SUCH),
                    (self.url(self.letter_doc, "not-hex"), "DELETE", None, NO_LINK),
                    (self.url(self.letter_doc, "A" * 32), "DELETE", None, NO_LINK),
                    (self.url("no-such-document", "0" * 32), "DELETE", None, doccat.NO_SUCH)):
                r = self.req(who, method, url, body)
                self.assertEqual((r.status_code, r.json()["detail"]), (404, said), (who, method, url, body))
        self.assertEqual((self.rows(), self.rows(self.stan_pid)), (0, 1), "nothing written")
        self.assertEqual(self.activity(), [])
        r = self.req("stan", "GET", f"/api/profiles/{self.stan_pid}/documents")   # stan's own row untouched
        self.assertEqual(r.json()["docs"][0]["links"][-1]["type"], "followup")

    def test_details_of_no_document_is_404(self):
        r = self.req("eddie", "PUT", f"/api/profiles/{self.pid}/documents/no-such-document/details", {"note": "x"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, doccat.NO_SUCH))
        with mock.patch.object(doccat, "change", side_effect=doccat.CatalogError(doccat.NO_SUCH)):   # weakened: a stub, words alone aren't a 404
            r = self.req("eddie", "PUT", self.url(self.lone_doc).replace("/links", "/details"), {"note": "x"})
        self.assertEqual(r.status_code, 400, "told by its type, not its words")

    def test_restore_of_a_blank_key_is_not_found(self):
        with self.assertRaises(doccat.NotFound) as r:
            with dbm.transaction(db):
                doccat.restore(db, self.pid, [{"key": "  ", "body": {"note": "x"}, "tags": []}], [])
        self.assertEqual(str(r.exception), doccat.NO_SUCH)

    def test_bad_references_in_words(self):
        for rec in ({"type": "nothing", "id": 1}, {"type": "followup", "id": 0}, {"type": "followup", "id": -2},  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
                    {"type": "followup", "id": 2 ** 70}, {"type": "x" * 20, "id": 1}):
            r = self.req("eddie", "POST", self.url(self.lone_doc), {"rec": rec})
            self.assertEqual((r.status_code, r.json()["detail"]), (400, doccat.REC_WORDS), rec)
        for body in ({"rec": {"type": "followup", "id": "1"}}, {"rec": {"type": "followup", "id": True}},
                     {"rec": {"type": "x" * 21, "id": 1}}, {"rec": {"type": "event", "key": VISIT}}, {}, {"rec": None}):
            self.assertEqual(self.req("eddie", "POST", self.url(self.lone_doc), body).status_code, 422, body)
        self.assertEqual(self.rows(), 0)

    def test_undo_both_ways(self):
        url = self.url(self.lone_doc)
        r = self.req("eddie", "POST", url, {"rec": {"type": "followup", "id": self.fu}})
        h = r.json()["links"][-1]["h"]
        self.assertEqual(self.req("eddie", "DELETE", f"{url}/{h}").status_code, 200)   # Link's Undo
        self.assertEqual(self.rows(), 0)
        made = self.links(self.letter_doc)[1]
        self.assertEqual((made["id"], made.get("from")), (self.visit_id, "import"))
        r = self.req("eddie", "DELETE", self.url(self.letter_doc, made["h"]))   # the visit the letter came with
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["id"] for x in r.json()["links"]], [self.letter_id])
        self.assertEqual(self.rows(), 1)
        self.assertEqual(self.activity()[-1], {"change": "unlink", "count": 1, "import": True})
        self.assertEqual(self.req("eddie", "DELETE", self.url(self.letter_doc, made["h"])).json()["detail"], NO_LINK, "hidden already")
        r = self.req("eddie", "POST", self.url(self.letter_doc), {"rec": {"type": "event", "id": self.visit_id}})   # Unlink's Undo
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.rows(), 0)
        self.assertEqual(r.json()["links"][1], made, "the link from the import listed again")
        self.assertEqual(self.activity()[-1], {"change": "link", "count": 1, "import": True}, "the import's link shown again")

    def test_unlinking_a_persons_link_the_import_also_made(self):   # (review of Tasks 1-2)
        with dbm.transaction(db):   # linked by a person before the import made it
            doccat.link(db, self.pid, LETTER, {"type": "event", "key": VISIT}, ROBIN["id"], made=False)
        made = self.links(self.letter_doc)[1]
        self.assertEqual((made["id"], made.get("from")), (self.visit_id, "import"), "listed once, as the import's")
        r = self.req("eddie", "DELETE", self.url(self.letter_doc, made["h"]))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["id"] for x in r.json()["links"]], [self.letter_id], "gone from the list, not still there")
        self.assertEqual(self.activity()[-1], {"change": "unlink", "count": 1, "import": True})

    def test_made_is_the_servers(self):
        """Nothing the request sends says a link is the import's: a DELETE of an h no row and no made link has is 404,
        whatever else is sent, and a made link is hidden under the reference rebuilt from the records."""
        h = doccat.rec_hash(db, {"type": "followup", "id": self.fu})   # never linked
        r = self.c["eddie"].request("DELETE", self.url(self.lone_doc, h), headers=H,
                                    json={"made": {"h": h, "rec": {"type": "followup", "id": self.fu}}})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, NO_LINK))
        self.assertEqual(self.rows(), 0)
        self.req("eddie", "DELETE", self.url(self.letter_doc, self.links(self.letter_doc)[1]["h"]))
        self.assertEqual([x["rec"] for x in doccat.link_rows(db, self.pid)], [{"type": "event", "key": VISIT}],
                         "the stored reference is the record's key, as stored")

    def test_already_linked_is_409(self):
        r = self.req("eddie", "POST", self.url(self.letter_doc), {"rec": {"type": "event", "id": self.visit_id}})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "That record is linked to this document already."))
        self.req("eddie", "POST", self.url(self.lone_doc), {"rec": {"type": "followup", "id": self.fu}})
        r = self.req("eddie", "POST", self.url(self.lone_doc), {"rec": {"type": "followup", "id": self.fu}})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "That record is linked to this document already."))
        self.assertEqual(self.rows(), 1)

    def test_viewer_sees_links(self):
        self.req("eddie", "POST", self.url(self.lone_doc), {"rec": {"type": "followup", "id": self.fu}})
        got = self.links(self.lone_doc, who="vera")
        self.assertEqual(got[-1], {"h": doccat.rec_hash(db, {"type": "followup", "id": self.fu}), "type": "followup", "id": self.fu})


def letter_pdf(text):
    """A fictional one-page PDF letter saying text."""
    d = pdfdoc.Document(title="A fictional letter")
    d.page().text(50, 740, text, size=12)
    return d.output()


NOTE_PDF = letter_pdf("A fictional note about a cleaning")


class AddLinked(unittest.TestCase):
    """Task 4: POST …/documents/add with link: each document added linked to the record in the Add's transaction, and
    waiting in the Inbox; a record not the profile's adds nothing; one already here (skip_known) linked instead."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.uid = {"robin": ROBIN["id"]}
        for n in ("eddie", "vera", "stan"):
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=PW)[0]
        cls.pid = prof.create_profile(db, "Lee (fictional)", owner_id=cls.uid["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cls.uid["eddie"], cls.pid))
        cls.stan_pid = prof.create_profile(db, "Stan's other (fictional)", owner_id=cls.uid["stan"])
        with dbm.transaction(db):
            cls.fu = followups.add(db, cls.pid, ROBIN, {"text": "Book a cleaning", "done": False, "due": "2026-11-14"})
            cls.jid = journal.add(db, cls.pid, ROBIN, {"kind": "note", "t": DAY, "title": "Jaw sore", "note": ""})
            cls.stan_fu = followups.add(db, cls.stan_pid, {"id": cls.uid["stan"], "username": "stan"},
                                        {"text": "Call the clinic", "done": False, "due": "2026-11-14"})
        cls.c = {}
        for n in ("robin", "eddie"):
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
            db.execute("DELETE FROM activity WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    def add(self, who, names, data=None, **kw):
        up = uploads.create(db, self.pid, self.uid[who])
        for n in names:
            uploads.add_file(db, self.pid, up, n, io.BytesIO(data or NOTE_PDF))
        uploads.finish(db, self.pid, up)
        return self.c[who].post(f"/api/profiles/{self.pid}/documents/add", headers=H, json={"upload": up, "files": names, **kw})

    def links(self, doc):
        return {d["doc"]: d["links"] for d in self.c["robin"].get(f"/api/profiles/{self.pid}/documents", headers=H).json()["docs"]}[doc]

    def served_id(self, eid):
        return next(e for e in served(self.pid)["events"] if e["id"] == eid)

    def counts(self):
        return {t: db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (self.pid,)).fetchone()[0]
                for t in ("imports", "events", "documents", "doc_links", "doc_catalog")}

    def activity(self):
        return [json.loads(crypto.dec(r["detail"])) for r in
                db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='documents' ORDER BY id", (self.pid,))]

    def test_added_from_a_record_is_linked_and_in_the_inbox(self):
        r = self.add("eddie", ["note.pdf"], data=letter_pdf("A fictional note, the first"), link={"type": "followup", "id": self.fu})
        self.assertEqual(r.status_code, 201, r.text)
        doc = r.json()["added"][0]["doc"]
        self.assertEqual(r.json()["linked"], [doc])
        self.assertIn(("followup", self.fu), {(x["type"], x.get("id")) for x in self.links(doc)})
        self.assertIs(self.served_id(r.json()["added"][0]["event"])["doc"]["filed"], False)
        self.assertEqual(self.activity(), [{"change": "add", "count": 1}, {"change": "link", "count": 1}])
        (row,) = doccat.link_rows(db, self.pid)
        self.assertEqual((row["state"], row["rec"]), ("linked", {"type": "followup", "id": self.fu}))

    def test_two_files_both_linked(self):
        up = uploads.create(db, self.pid, self.uid["robin"])
        uploads.add_file(db, self.pid, up, "a.pdf", io.BytesIO(letter_pdf("A fictional page a")))
        uploads.add_file(db, self.pid, up, "b.pdf", io.BytesIO(letter_pdf("A fictional page b")))
        uploads.finish(db, self.pid, up)
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/documents/add", headers=H,
                                 json={"upload": up, "files": ["a.pdf", "b.pdf"], "link": {"type": "journal", "id": self.jid}})
        self.assertEqual(r.status_code, 201, r.text)
        docs = [x["doc"] for x in r.json()["added"]]
        self.assertEqual(r.json()["linked"], docs)
        for d in docs:
            self.assertIn(("journal", self.jid), {(x["type"], x.get("id")) for x in self.links(d)})
        self.assertEqual(self.activity(), [{"change": "add", "count": 2}, {"change": "link", "count": 2}])

    def test_without_link_no_linked_key(self):
        r = self.add("eddie", ["plain.pdf"], data=letter_pdf("A fictional plain letter"))
        self.assertEqual(r.status_code, 201, r.text)
        self.assertNotIn("linked", r.json())
        self.assertEqual(doccat.link_rows(db, self.pid), [])

    def test_a_bad_record_adds_nothing(self):
        before = self.counts()
        for link, status, said in (({"type": "followup", "id": self.stan_fu}, 404, doccat.NO_REC),
                                   ({"type": "event", "id": 2 ** 40}, 404, doccat.NO_REC),
                                   ({"type": "nothing", "id": 1}, 400, doccat.REC_WORDS),  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
                                   ({"type": "followup", "id": 0}, 400, doccat.REC_WORDS)):
            r = self.add("eddie", ["bad.pdf"], data=letter_pdf("A fictional letter never added"), link=link)
            self.assertEqual((r.status_code, r.json()["detail"]), (status, said), link)
            self.assertEqual(self.counts(), before, link)
        for bad in ({"type": "followup", "id": "1"}, {"type": "followup"}, {"type": "x" * 21, "id": 1}):
            r = self.add("eddie", ["bad.pdf"], data=letter_pdf("A fictional letter never added"), link=bad)
            self.assertEqual(r.status_code, 422, bad)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.activity(), [])

    def test_a_bad_record_reads_no_file(self):
        """The record is checked before any file is read."""
        with mock.patch("server.doc_add.check", side_effect=AssertionError("a file read")):   # weakened: a spy, the record is refused first
            r = self.add("eddie", ["bad.pdf"], data=letter_pdf("A fictional letter never read"),
                         link={"type": "followup", "id": self.stan_fu})
        self.assertEqual(r.status_code, 404, r.text)

    def test_already_here_is_linked(self):
        data = letter_pdf("A fictional letter added twice")
        r = self.add("eddie", ["twice.pdf"], data=data)
        doc = r.json()["added"][0]["doc"]
        r = self.add("eddie", ["twice.pdf"], data=data, link={"type": "followup", "id": self.fu}, skip_known=True)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["added"], [])
        self.assertEqual([x["doc"] for x in r.json()["skipped"]], [doc])
        self.assertEqual(r.json()["linked"], [doc])
        self.assertIn(("followup", self.fu), {(x["type"], x.get("id")) for x in self.links(doc)})
        self.assertEqual(self.activity(), [{"change": "add", "count": 1}, {"change": "link", "count": 1}])
        r = self.add("eddie", ["twice.pdf"], data=data, link={"type": "followup", "id": self.fu}, skip_known=True)
        self.assertEqual((r.status_code, r.json()["linked"]), (201, [doc]), "linked already: still named, nothing written")
        self.assertEqual(len(doccat.link_rows(db, self.pid)), 1)
        self.assertEqual(self.activity()[-1], {"change": "link", "count": 1}, "no second line for a link there already")
        r = self.add("eddie", ["twice.pdf"], data=data, link={"type": "journal", "id": self.jid})
        self.assertEqual(r.status_code, 409, "without skip_known, still refused as Already here")
        self.assertEqual(len(doccat.link_rows(db, self.pid)), 1)

    def test_already_here_reshows_a_hidden_import_link(self):
        """(review of Tasks 4-5) An Add from the record the file came with, whose link a person hid: the import's link
        shown again, no person's row left, logged as the import's."""
        data = letter_pdf("A fictional letter hidden from its record")
        r = self.add("eddie", ["hid.pdf"], data=data)
        doc, event = r.json()["added"][0]["doc"], r.json()["added"][0]["event"]
        (own,) = self.links(doc)
        r = self.c["eddie"].request("DELETE", f"/api/profiles/{self.pid}/documents/{doc}/links/{own['h']}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["state"] for x in doccat.link_rows(db, self.pid)], ["unlinked"])
        r = self.add("eddie", ["hid.pdf"], data=data, link={"type": "event", "id": event}, skip_known=True)
        self.assertEqual((r.status_code, r.json()["linked"]), (201, [doc]), r.text)
        self.assertEqual(doccat.link_rows(db, self.pid), [], "no person's row: the import's link is back")
        self.assertEqual(self.links(doc), [own])
        self.assertEqual(self.activity()[-1], {"change": "link", "count": 1, "import": True})

    def test_already_here_on_a_hidden_record_isnt_linked(self):
        """(review of Tasks 10-11) A file already here whose every record is hidden on the Timeline: skipped, never
        named in `linked` and no row written (a link to a document the page can't list would be one nobody sees)."""
        data = letter_pdf("A fictional letter on a hidden record")
        r = self.add("eddie", ["hidden.pdf"], data=data)
        doc, event = r.json()["added"][0]["doc"], r.json()["added"][0]["event"]
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/edits", json={"event": event, "action": "hide"}, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        hid = r.json()["id"]
        try:
            before = self.activity()
            # weakened: a spy on what's asked to be linked. The outcome alone can't pin doc_add's `hidden` guard:
            # without it, doccat.first_event finds no listed record for the document and it's skipped all the same
            with mock.patch.object(doc_add, "_already_linked", wraps=doc_add._already_linked) as asked:
                r = self.add("eddie", ["hidden.pdf"], data=data, link={"type": "followup", "id": self.fu}, skip_known=True)
            self.assertEqual(r.status_code, 201, r.text)
            self.assertEqual([c.args[2] for c in asked.call_args_list], [[]], "the hidden one is never asked to be linked")
            self.assertEqual((r.json()["added"], [x["doc"] for x in r.json()["skipped"]], r.json()["linked"]), ([], [doc], []))
            self.assertEqual(doccat.link_rows(db, self.pid), [])
            self.assertEqual(self.activity(), before, "nothing added, nothing linked: nothing logged")
        finally:
            self.assertEqual(self.c["robin"].delete(f"/api/profiles/{self.pid}/edits/{hid}", headers=H).status_code, 200)

    def test_already_here_its_own_record(self):
        """A file already here, linked to the record it came with: that's a link the import made, named, nothing written."""
        data = letter_pdf("A fictional letter on its own record")
        r = self.add("eddie", ["own.pdf"], data=data)
        doc, event = r.json()["added"][0]["doc"], r.json()["added"][0]["event"]
        r = self.add("eddie", ["own.pdf"], data=data, link={"type": "event", "id": event}, skip_known=True)
        self.assertEqual((r.status_code, r.json()["linked"]), (201, [doc]), r.text)
        self.assertEqual(doccat.link_rows(db, self.pid), [])

    def test_a_viewer_cant(self):
        db.execute("INSERT OR IGNORE INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (self.uid["vera"], self.pid))
        c = TestClient(main.app)
        c.post("/api/login", json={"username": "vera", "password": PW}, headers=H)
        up = uploads.create(db, self.pid, self.uid["robin"])
        uploads.add_file(db, self.pid, up, "v.pdf", io.BytesIO(letter_pdf("A fictional letter of a viewer")))
        uploads.finish(db, self.pid, up)
        r = c.post(f"/api/profiles/{self.pid}/documents/add", headers=H,
                   json={"upload": up, "files": ["v.pdf"], "link": {"type": "followup", "id": self.fu}})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(doccat.link_rows(db, self.pid), [])


class Deletion(unittest.TestCase):
    """Task 5: a person's Remove of a record Sanguity keeps itself takes its link rows, in the same transaction, and a
    document's Delete takes its own; an import undone keeps them for its return (owner question 3)."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.pid = prof.create_profile(db, "Jo (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "deletion-set"),
                            [{"id": 1, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0200", "key": LONE}],
                            {"scan.pdf": b"%PDF-1.4 a fictional scan of Jo's"}))
        (cls.lone_doc,) = (d["doc"] for d in documents.listing(db, cls.pid)["docs"])

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    def rows(self, rec_hash=None, doc_hash=None):
        sql, args = "SELECT COUNT(*) FROM doc_links WHERE profile_id=?", [self.pid]
        if rec_hash:
            sql, args = sql + " AND rec_hash=?", args + [rec_hash]
        if doc_hash:
            sql, args = sql + " AND doc_hash=?", args + [doc_hash]
        return db.execute(sql, args).fetchone()[0]

    def links(self, doc):
        return {d["doc"]: d["links"] for d in documents.listing(db, self.pid)["docs"]}[doc]

    def own_kinds(self):
        """(type, make() -> id, remove(id)) of each record Sanguity keeps itself, made and removed by its module."""
        pid = self.pid
        yield ("bill", lambda: costplan.save_bill(db, pid, ROBIN, costplan.check_bill(
                   {"service": DAY, "provider": "Harbor Dental (fictional)", "amount": 80})),
               lambda i: costplan.drop_bill(db, pid, i))
        yield ("plan", lambda: costplan.save_plan(db, pid, ROBIN, {"start": "2026-01-01", "deductible": 500, "oop": 3000}),
               lambda i: costplan.drop_plan(db, pid, i))
        yield ("followup", lambda: followups.add(db, pid, ROBIN, {"text": "Book a cleaning", "done": False, "due": "2026-11-14"}),
               lambda i: followups.remove(db, pid, i))
        yield ("request", lambda: rec_requests.add(db, pid, ROBIN, rec_requests.check({"to": "Harbor Dental (fictional)"}, clock_day())),
               lambda i: rec_requests.remove(db, pid, i))
        yield ("med", lambda: medications.add_own(db, pid, ROBIN, {"name": "Ibuprofen", "start": DAY}),
               lambda i: medications.remove_own(db, pid, i))
        yield ("journal", lambda: journal.add(db, pid, ROBIN, {"kind": "note", "t": DAY, "title": "Jaw sore", "note": ""}),
               lambda i: journal.remove(db, pid, i))
        yield ("appeal", lambda: appeals.add(db, pid, ROBIN, appeals.check({"claim": "fict:CL-1", "rule": "aca", "level": "internal",   # (#1673)
                                                                            "care": "after", "denied": "2026-11-01"})),
               lambda i: appeals.remove(db, pid, i))

    def test_a_records_remove_takes_its_links(self):
        kinds = list(self.own_kinds())
        self.assertEqual([k for k, _, _ in kinds], list(doccat.REC_TYPES), "every type a link names")
        for kind, make, remove in kinds:
            with self.subTest(kind):
                with dbm.transaction(db):
                    rid, keep = make(), make() if kind != "plan" else None
                    ref = {"type": kind, "id": rid}
                    doccat.link(db, self.pid, LONE, doccat.ref_of(db, self.pid, ref), ROBIN["id"], made=False)
                    if keep:
                        doccat.link(db, self.pid, LONE, {"type": kind, "id": keep}, ROBIN["id"], made=False)
                h = doccat.rec_hash(db, ref)
                self.assertEqual(self.rows(rec_hash=h), 1)
                rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
                with dbm.transaction(db):
                    remove(rid)
                self.assertEqual(self.rows(rec_hash=h), 0)
                self.assertGreater(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev)
                if keep:
                    self.assertEqual(self.rows(rec_hash=doccat.rec_hash(db, {"type": kind, "id": keep})), 1, "another's stays")
                    with dbm.transaction(db):
                        remove(keep)
                self.assertNotIn(kind, {x["type"] for x in self.links(self.lone_doc)})

    def test_a_remove_of_nothing_takes_nothing(self):
        with dbm.transaction(db):
            fu = followups.add(db, self.pid, ROBIN, {"text": "Call back", "done": False, "due": "2026-11-14"})
            doccat.link(db, self.pid, LONE, {"type": "followup", "id": fu}, ROBIN["id"], made=False)
        with dbm.transaction(db):   # a records medication's change isn't one of the person's own: remove_own leaves it
            mid = medications._save(db, self.pid, ROBIN, {"key": "rx:fictional", "hidden": True})
            db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, ?, ?, ?, 'linked', 0)",
                       (self.pid, doccat.key_hash(db, LONE), doccat.rec_hash(db, {"type": "med", "id": mid}), records._enc({})))
        with dbm.transaction(db):
            self.assertIsNone(medications.remove_own(db, self.pid, mid))
            self.assertIsNone(followups.remove(db, self.pid, fu + 1000))
            self.assertFalse(costplan.drop_bill(db, self.pid, 10 ** 9))
        self.assertEqual(self.rows(), 2)
        self.assertEqual(doccat.drop_links(db, self.pid), 0, "nothing named, nothing taken")

    def test_drop_links(self):
        with dbm.transaction(db):
            fu = followups.add(db, self.pid, ROBIN, {"text": "Call back", "done": False, "due": "2026-11-14"})
            doccat.link(db, self.pid, LONE, {"type": "followup", "id": fu}, ROBIN["id"], made=False)
        rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
        with dbm.transaction(db):
            self.assertEqual(doccat.drop_links(db, self.pid, ref={"type": "followup", "id": fu + 1}), 0)
            self.assertEqual(doccat.drop_links(db, self.pid, doc_key="fhir:DocumentReference/none"), 0)
        self.assertEqual(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev, "nothing deleted: no bump")
        with dbm.transaction(db):
            self.assertEqual(doccat.drop_links(db, self.pid, doc_key=LONE), 1)
        self.assertGreater(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev)
        self.assertEqual(self.rows(), 0)

    def test_a_documents_delete_takes_its_links(self):
        with dbm.transaction(db):
            fu = followups.add(db, self.pid, ROBIN, {"text": "Bring the letter", "done": False, "due": "2026-11-14"})
            doccat.link(db, self.pid, LONE, {"type": "followup", "id": fu}, ROBIN["id"], made=False)
        up = uploads.create(db, self.pid, ROBIN["id"])
        uploads.add_file(db, self.pid, up, "added.pdf", io.BytesIO(letter_pdf("A fictional letter deleted again")))
        uploads.finish(db, self.pid, up)
        got = doc_add.add(db, self.pid, ROBIN, up, ["added.pdf"], link={"type": "followup", "id": fu})
        doc = got["added"][0]["doc"]
        (dh,) = {r["doc_hash"] for r in doccat.link_rows(db, self.pid)} - {doccat.key_hash(db, LONE)}
        self.assertEqual(self.rows(doc_hash=dh), 1)
        doc_add.delete(db, self.pid, doc, ROBIN)
        self.assertEqual(self.rows(doc_hash=dh), 0)
        self.assertEqual(self.rows(rec_hash=doccat.rec_hash(db, {"type": "followup", "id": fu})), 1, "the follow-up's other link stays")
        self.assertEqual(self.rows(), 1)

    def test_a_link_to_a_deleted_document_goes_from_the_other_document(self):   # (#1398)
        up = uploads.create(db, self.pid, ROBIN["id"])
        uploads.add_file(db, self.pid, up, "target.pdf", io.BytesIO(letter_pdf("A fictional letter others link to")))
        uploads.finish(db, self.pid, up)
        got = doc_add.add(db, self.pid, ROBIN, up, ["target.pdf"])["added"][0]
        ref = {"type": "event", "key": edits.event_key(db, self.pid, got["event"])}
        with dbm.transaction(db):
            doccat.link(db, self.pid, LONE, ref, ROBIN["id"], made=False)
        h = doccat.rec_hash(db, ref)
        self.assertEqual(self.rows(rec_hash=h), 1)
        doc_add.delete(db, self.pid, got["doc"], ROBIN)
        self.assertEqual(self.rows(rec_hash=h), 0)
        self.assertEqual([x for x in self.links(self.lone_doc) if x.get("gone")], [], "no \"no longer here\" left")

    def test_an_import_undone_keeps_them(self):
        visit = {"type": "event", "key": "fhir:Encounter/jo-1"}
        data = {"events": [{"id": 1, "t": DAY + "T15:00:00", "k": "visit", "title": "Dental visit", "key": visit["key"]}], "details": {}}
        with dbm.transaction(db):
            iid = records.store(db, self.pid, data, "upload", fmt="fhir")
            doccat.link(db, self.pid, LONE, visit, ROBIN["id"], made=False)
        h = doccat.rec_hash(db, visit)
        history.undo(db, self.pid, iid, ROBIN)
        self.assertEqual(self.rows(rec_hash=h), 1, "kept for the import's return")
        self.assertEqual(self.links(self.lone_doc)[-1], {"h": h, "type": "event", "gone": True})
        with dbm.transaction(db):
            records.store(db, self.pid, data, "upload", fmt="fhir")
        back = self.links(self.lone_doc)[-1]
        self.assertEqual((back["h"], back["type"], back.get("gone")), (h, "event", None))
        self.assertEqual(back["id"], by_key(self.pid, visit["key"])["id"], "the link names the visit again")

    def test_a_profiles_deletion_cascades(self):
        pid = prof.create_profile(db, "Pat (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            fu = followups.add(db, pid, ROBIN, {"text": "Call back", "done": False, "due": "2026-11-14"})
            doccat.link(db, pid, LONE, {"type": "followup", "id": fu}, ROBIN["id"], made=False)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (pid,)).fetchone()[0], 1)
        prof.delete_profile(db, pid)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (pid,)).fetchone()[0], 0)


class ExportRestore(unittest.TestCase):
    """Task 6: Export everything carries the links (data.json's docLinks, each by its document's key and its record's
    reference) and loading it puts them back, a record Sanguity keeps itself by the id its row is written with (or the
    row found here); a link whose record isn't brought is dropped and counted. A damaged part is refused whole, in
    words. A share link carries none."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.pid = prof.create_profile(db, "Lee (fictional)", owner_id=ROBIN["id"])
        cls.events = [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Letter from Dr. Lin", "key": LETTER},
                      {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0100", "key": LONE},
                      {"id": 3, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": VISIT}]
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "export-set"), cls.events,
                                                  {"letter.pdf": b"%PDF-1.4 a fictional letter", "scan.pdf": b"%PDF-1.4 a fictional scan"},
                                                  {3: {"type": "file", "url": "letter.pdf"}}))
        pid = cls.pid
        with dbm.transaction(db):
            # one of each record Sanguity keeps itself, a second follow-up first so the linked one's id isn't 1
            followups.add(db, pid, ROBIN, {"text": "Call the clinic", "done": False, "due": "2026-11-10"})
            cls.own = {"bill": costplan.save_bill(db, pid, ROBIN, costplan.check_bill(
                           {"service": DAY, "provider": "Harbor Dental (fictional)", "amount": 80})),
                       "plan": costplan.save_plan(db, pid, ROBIN, {"start": "2026-01-01", "deductible": 500, "oop": 3000}),
                       "followup": followups.add(db, pid, ROBIN, {"text": "Book a cleaning", "done": False, "due": "2026-11-14"}),
                       "request": rec_requests.add(db, pid, ROBIN, rec_requests.check({"to": "Harbor Dental (fictional)"}, clock_day())),
                       "med": medications.add_own(db, pid, ROBIN, {"name": "Ibuprofen", "start": DAY}),
                       "journal": journal.add(db, pid, ROBIN, {"kind": "note", "t": DAY, "title": "Jaw sore",
                                                               "note": "Sore after the cleaning."}),
                       "appeal": appeals.add(db, pid, ROBIN, appeals.check({"claim": "fict:CL-1", "rule": "aca", "level": "internal",   # (#1673)
                                                                            "care": "after", "denied": "2026-11-01"}))}
            doccat.link(db, pid, LONE, {"type": "event", "key": VISIT}, ROBIN["id"], made=False)
            for t in doccat.REC_TYPES:
                doccat.link(db, pid, LONE, {"type": t, "id": cls.own[t]}, ROBIN["id"], made=False)
            ref = {"type": "event", "key": VISIT}   # the letter's visit, a link the import made, hidden
            doccat.unlink(db, pid, LETTER, doccat.rec_hash(db, ref), made={"h": doccat.rec_hash(db, ref), "rec": ref})
        cls.c = TestClient(main.app)
        assert cls.c.post("/api/login", json={"username": "robin", "password": PW}, headers=H).status_code == 200

    def exported(self):
        r = self.c.get(f"/api/profiles/{self.pid}/export", headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    @staticmethod
    def described(pid):
        """Each document's links by its title: (type, the record's words, from, gone) in the listing's order."""
        evs = {e["id"]: e for e in served(pid)["events"]}
        words = {"followup": lambda i: followups.get(db, pid, i)["text"], "journal": lambda i: journal.listing(db, pid, [i])[0]["title"],
                 "med": lambda i: medications.get(db, pid, i)["name"], "bill": lambda i: costplan.bill(db, pid, i)["provider"],
                 "plan": lambda i: next(p["start"] for p in costplan.plans(db, pid) if p["id"] == i),
                 "request": lambda i: rec_requests.get(db, pid, i)["to"], "event": lambda i: evs[i]["title"],
                 "appeal": lambda i: appeals.get(db, pid, i)["level"]}   # (#1673)
        return {evs[d["events"][0]]["title"]: [(x["type"], None if x.get("gone") else words[x["type"]](x["id"]), x.get("from"), x.get("gone"))
                                               for x in d["links"]]
                for d in documents.listing(db, pid)["docs"]}

    def test_the_export_holds_them(self):
        with zipfile.ZipFile(io.BytesIO(self.exported())) as z:
            data = json.loads(z.read("data.json"))
        self.assertEqual(data["docLinks"], doccat.links_for_export(db, self.pid))
        self.assertEqual(data["docLinks"][0], {"doc": LONE, "rec": {"type": "event", "key": VISIT}, "state": "linked"})
        self.assertEqual(data["docLinks"][-1], {"doc": LETTER, "rec": {"type": "event", "key": VISIT}, "state": "unlinked"})
        self.assertEqual({x["rec"].get("id") for x in data["docLinks"][1:-1]}, set(self.own.values()))
        fu = next(x for x in data["followups"] if x["id"] == self.own["followup"])
        self.assertEqual(fu["text"], "Book a cleaning", "an own record keeps its row id, as its part lists it")
        self.assertEqual(export.brings(data).get("docLinks"), 9)  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18

    def test_round_trip_into_a_new_profile(self):
        new = prof.create_profile(db, "Lee again (fictional)", owner_id=ROBIN["id"])
        export.import_archive(db, new, io.BytesIO(self.exported()))
        before = self.described(self.pid)
        self.assertEqual(self.described(new), before)
        self.assertEqual([x[:2] for x in before["Scan 0100"]],
                         [("event", "Scan 0100"), ("event", "Dental visit"), ("bill", "Harbor Dental (fictional)"), ("plan", "2026-01-01"),
                          ("followup", "Book a cleaning"), ("request", "Harbor Dental (fictional)"), ("med", "Ibuprofen"),
                          ("journal", "Jaw sore"), ("appeal", "internal")])  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
        self.assertEqual([x[:2] for x in before["Letter from Dr. Lin"]], [("event", "Letter from Dr. Lin")], "still hidden")
        fu = next(x for x in documents.listing(db, new)["docs"] if x["links"] and x["links"][-1]["type"] == "appeal")["links"][4]  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
        self.assertEqual(fu["id"], next(f["id"] for f in followups.listing(db, new) if f["text"] == "Book a cleaning"))
        self.assertNotEqual(fu["id"], self.own["followup"], "the new follow-up's id, not the old one's")
        # loaded again over itself: every record here already, so every link is too, none twice
        data = json.loads(zipfile.ZipFile(io.BytesIO(self.exported())).read("data.json"))
        rows = db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (new,)).fetchone()[0]
        with dbm.transaction(db):
            n = export.restore(db, new, data, lambda f: None, [])
        self.assertEqual((n["docLinks"], n["docLinks_dropped"]), (0, 0))
        self.assertGreaterEqual(n["here"], 8)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_links WHERE profile_id=?", (new,)).fetchone()[0], rows)
        self.assertEqual(self.described(new), before)

    def test_a_link_whose_record_isnt_brought_is_dropped(self):
        new = prof.create_profile(db, "Lee, dropped (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            n = export.restore(db, new, {"docLinks": [{"doc": LONE, "rec": {"type": "followup", "id": 77}, "state": "linked"},
                                                      {"doc": LONE, "rec": {"type": "event", "key": VISIT}, "state": "linked"}]},
                               lambda f: None, [])
        self.assertEqual((n["docLinks"], n["docLinks_dropped"]), (1, 1))
        self.assertEqual([r["rec"] for r in doccat.link_rows(db, new)], [{"type": "event", "key": VISIT}],
                         "an event's is written as it is, its record here or not")

    def test_a_damaged_part_is_refused_whole(self):
        with self.assertRaises(ValueError) as r:
            export.check_parts({"docLinks": [{"doc": "k", "rec": {"type": "nothing", "id": 1}, "state": "linked"}]})  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
        self.assertEqual(str(r.exception), "The export's document link 1 can't be loaded: A record is an event, a bill, a plan year, "
                                           "a follow-up, a records request, a medication of your own, a journal entry or an appeal.")  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
        types = "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own, a journal entry or an appeal."  # claim appeals 1 (#1673): an appeal is a record now  # owner OK 2026-12-18
        for x, why in (("k", "it isn't an object"), ({"doc": "", "rec": {"type": "event", "key": "k"}, "state": "linked"},
                                                        "its document's key isn't text of at most 4000 characters"),
                       ({"doc": "k" * 4001, "rec": {"type": "event", "key": "k"}, "state": "linked"},
                        "its document's key isn't text of at most 4000 characters"),
                       ({"doc": "k", "rec": {"type": "event", "key": " "}, "state": "linked"}, types),
                       ({"doc": "k", "rec": {"type": "event", "key": "k" * 4001}, "state": "linked"}, types),
                       ({"doc": "k", "rec": {"type": "event", "id": 3}, "state": "linked"}, types),
                       ({"doc": "k", "rec": {"type": "followup", "id": True}, "state": "linked"}, types),
                       ({"doc": "k", "rec": {"type": "followup", "id": 0}, "state": "linked"}, types),
                       ({"doc": "k", "rec": {"type": "followup", "id": 2 ** 63}, "state": "linked"}, types),
                       ({"doc": "k", "rec": "followup", "state": "linked"}, types),
                       ({"doc": "k", "rec": {"type": "followup", "id": 1}, "state": "hidden"}, "its state isn't linked or unlinked")):
            with self.assertRaises(ValueError, msg=x) as r:
                export.check_parts({"docLinks": [x]})
            self.assertEqual(str(r.exception), f"The export's document link 1 can't be loaded: {why.rstrip('.')}.")
        self.assertEqual(doccat.link_from_export({"doc": "k", "rec": {"id": 4, "type": "bill", "extra": 1}, "state": "unlinked"}),
                         {"doc": "k", "rec": {"type": "bill", "id": 4}, "state": "unlinked"}, "only what a reference holds")
        many = {"docLinks": [{"doc": "k", "rec": {"type": "journal", "id": i + 1}, "state": "linked"}
                             for i in range(doccat.PROFILE_LINKS_MOST + 1)]}
        with self.assertRaises(ValueError) as r:
            export.check_parts(many)
        self.assertEqual(str(r.exception), "The export has 20,001 document links, and a profile keeps at most 20,000 document links. "
                                           "Remove some in the profile it came from, then export it again.")
        # past a document's cap with the profile's own: refused, nothing kept
        new = prof.create_profile(db, "Lee, full (fictional)", owner_id=ROBIN["id"])
        over = {"docLinks": [{"doc": LONE, "rec": {"type": "event", "key": f"k{i}"}, "state": "linked"}
                             for i in range(doccat.LINKS_MOST + 1)]}
        with self.assertRaises(ValueError) as r:
            with dbm.transaction(db):
                export.restore(db, new, over, lambda f: None, [])
        self.assertEqual(str(r.exception), "A document links to at most 200 records.")
        self.assertEqual(doccat.link_rows(db, new), [])

    def test_share_links_carry_none(self):
        with dbm.transaction(db):
            token, _ = share_links.create(db, self.pid, {"id": ROBIN["id"], "username": "robin"}, "",
                                          {"sections": list(share_links.SECTION_IDS), "labs": [], "from": None, "to": None}, 24)
        view = json.dumps(share_links.build(db, share_links.find(db, token), today=DAY))
        for word in ('"links"', "docLinks", "_docLinks", doccat.MADE, "/documents/", "Scan 0100"):
            self.assertNotIn(word, view)


def _upload(pid, name, data):
    from server import uploads
    up = uploads.create(db, pid, ROBIN["id"])
    uploads.add_file(db, pid, up, name, io.BytesIO(data))
    uploads.finish(db, pid, up, unzip=True)
    return up


class ScannedResultsFollow(unittest.TestCase):
    """(#1398) Results read from a document keep its first record's key beside its id, so they keep their document when an
    Export is loaded or an import undone and loaded again gives the documents new ids."""

    @classmethod
    def setUpClass(cls):
        robin()
        cls.pid = prof.create_profile(db, "Kit (fictional)", owner_id=ROBIN["id"])
        cls.events = [{"id": 1, "t": DAY + "T11:00:00", "k": "document", "title": "Lab report scan", "key": REPORT},
                      {"id": 2, "t": DAY + "T07:00:00", "k": "labitem", "title": "Lipid panel", "key": "scan-labs:quest:lipid"},
                      {"id": 3, "t": DAY + "T07:00:00", "k": "lab", "title": "1 result", "key": "scan-labs:labday:" + DAY}]
        cls.files = {"report.pdf": b"%PDF-1.4 a fictional lab report"}
        cls.folder = os.path.join(TMP, "scanned-set")
        prof.import_dataset(db, cls.pid, dataset(cls.folder, cls.events[:1], cls.files))
        cls.doc = cls.doc_of(cls.pid)
        cls.key = doccat.scan_key(db, cls.pid, cls.doc)
        scan = {"doc": cls.doc, "key": cls.key}
        prof.import_dataset(db, cls.pid, dataset(cls.folder, cls.events, cls.files, {
            2: {"type": "result", "name": "Lipid panel", "rows": [], "scan": dict(scan)}, 3: {"type": "labday", "ids": [2], "scan": dict(scan)}}))
        cls.c = TestClient(main.app)
        assert cls.c.post("/api/login", json={"username": "robin", "password": PW}, headers=H).status_code == 200

    @staticmethod
    def doc_of(pid):
        e = next(e for e in served(pid)["events"] if e.get("key") == REPORT)
        return documents.DOC_URL.search(json.loads(records.details(db, pid, [e["id"]])[0])["details"][str(e["id"])]["url"]).group(1)

    def seen(self, pid):
        """(the report's document id, its links' record titles, the scan.doc each result's details now say)."""
        doc = self.doc_of(pid)
        evs = {e["id"]: e for e in served(pid)["events"]}
        links = {d["doc"]: d["links"] for d in documents.listing(db, pid)["docs"]}[doc]
        said = {evs[i]["title"]: json.loads(records.details(db, pid, [i])[0])["details"][str(i)]["scan"]["doc"] for i in evs if evs[i]["k"] != "document"}
        return doc, sorted(evs[x["id"]]["title"] for x in links if x.get("id") in evs), said

    def test_the_key_is_the_first_records(self):
        self.assertEqual(self.key, REPORT)
        self.assertIsNone(doccat.scan_key(db, self.pid, "no-such-document"))
        self.assertEqual(self.seen(self.pid)[1], ["1 result", "Lab report scan", "Lipid panel"])

    def test_an_export_loaded_into_a_new_profile_keeps_every_link(self):
        r = self.c.get(f"/api/profiles/{self.pid}/export", headers=H)
        self.assertEqual(r.status_code, 200)
        new = prof.create_profile(db, "Kit again (fictional)", owner_id=ROBIN["id"])
        export.import_archive(db, new, io.BytesIO(r.content))
        doc, titles, said = self.seen(new)
        self.assertNotEqual(doc, self.doc, "the document has a new id")
        self.assertEqual(titles, ["1 result", "Lab report scan", "Lipid panel"])
        self.assertEqual(set(said.values()), {doc}, "the drawer's Open the document is given the document here")

    def test_an_import_undone_and_loaded_again_keeps_every_link(self):
        pid = prof.create_profile(db, "Kit undone (fictional)", owner_id=ROBIN["id"])
        scan = {"doc": "an-older-id", "key": REPORT}
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "scanned-again"), self.events, self.files, {
            2: {"type": "result", "name": "Lipid panel", "rows": [], "scan": dict(scan)}, 3: {"type": "labday", "ids": [2], "scan": dict(scan)}}))
        doc, titles, said = self.seen(pid)
        self.assertEqual(titles, ["1 result", "Lab report scan", "Lipid panel"])
        self.assertEqual(set(said.values()), {doc})

    def test_results_saved_before_have_no_key_and_work_as_they_did(self):
        pid = prof.create_profile(db, "Kit old (fictional)", owner_id=ROBIN["id"])
        folder = os.path.join(TMP, "scanned-old")
        prof.import_dataset(db, pid, dataset(folder, self.events[:1], self.files))
        doc = self.doc_of(pid)
        prof.import_dataset(db, pid, dataset(folder, self.events, self.files, {
            2: {"type": "result", "name": "Lipid panel", "rows": [], "scan": {"doc": doc}}, 3: {"type": "labday", "ids": [2], "scan": {"doc": doc}}}))
        self.assertEqual(self.seen(pid)[1], ["1 result", "Lab report scan", "Lipid panel"])

    def test_a_key_naming_nothing_here_resolves_to_nothing(self):
        pid = prof.create_profile(db, "Kit other (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "scanned-other"), self.events, self.files, {
            2: {"type": "result", "name": "Lipid panel", "rows": [], "scan": {"doc": "gone-id", "key": "fhir:DocumentReference/not-here"}},
            3: {"type": "labday", "ids": [2], "scan": {"doc": "gone-id", "key": "fhir:DocumentReference/not-here"}}}))
        doc, titles, said = self.seen(pid)
        self.assertEqual(titles, ["Lab report scan"])
        self.assertEqual(set(said.values()), {"gone-id"})

    def test_two_documents_sharing_a_key_resolve_to_none(self):
        pid = prof.create_profile(db, "Kit twin (fictional)", owner_id=ROBIN["id"])
        events = [{"id": 1, "t": DAY + "T11:00:00", "k": "document", "title": "One", "key": REPORT},
                  {"id": 2, "t": DAY + "T12:00:00", "k": "document", "title": "Two", "key": REPORT},
                  {"id": 3, "t": DAY + "T07:00:00", "k": "labitem", "title": "Lipid panel", "key": "scan-labs:quest:lipid"}]
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "scanned-twin"), events, {"a.pdf": b"%PDF-1.4 a", "b.pdf": b"%PDF-1.4 b"},
                                             {3: {"type": "result", "name": "Lipid panel", "rows": [], "scan": {"doc": "gone", "key": REPORT}}}))
        evs = {e["title"]: e["id"] for e in served(pid)["events"]}
        links = [x for d in documents.listing(db, pid)["docs"] for x in d["links"] if x.get("id") == evs.get("Lipid panel")]
        self.assertEqual(links, [])

    def test_a_read_saved_through_the_job_carries_the_key(self):
        sys.path.insert(0, os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs"))
        from server import jobs
        pid = prof.create_profile(db, "Kit read (fictional)", owner_id=ROBIN["id"])
        pdf = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs", "quest", "quest-report.pdf")
        with open(pdf, "rb") as f:
            added = doc_add.add(db, pid, ROBIN, _upload(pid, "report.pdf", f.read()), ["report.pdf"])["added"][0]
        doc = added["doc"]
        p = mock.patch.object(jobs, "_q", None)   # weakened: each job run here, in turn (run), not on the worker queue too
        p.start()
        self.addCleanup(p.stop)
        jid = jobs.read_results(db, pid, doc, ROBIN["id"])
        def reach(want):   # run here or by the app's own worker, whichever takes it first
            jobs.run(jid)
            for _ in range(600):
                state = db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()["state"]
                if state not in ("queued", "running"):
                    break
                time.sleep(0.05)
            self.assertEqual(state, want)
        reach("preview")
        jobs.confirm(db, pid, jid, ROBIN["id"])
        reach("done")
        key = doccat.scan_key(db, pid, doc)
        self.assertTrue(key)
        found = [d["scan"] for d in json.loads(records.details(db, pid, [e["id"] for e in served(pid)["events"]])[0])["details"].values()
                 if isinstance(d, dict) and d.get("scan")]
        self.assertTrue(found)
        self.assertTrue(all(x == {"doc": doc, "key": key} for x in found), found)

    def test_a_saved_read_gets_the_key(self):
        from server import jobs
        data = {"details": {"1": {"type": "result", "scan": {"doc": self.doc}}, "2": {"type": "labday", "scan": {"doc": "no-such"}}, "3": {"type": "x"}}}
        jobs._keyed_scan(db, self.pid, data)
        self.assertEqual(data["details"]["1"]["scan"], {"doc": self.doc, "key": REPORT})
        self.assertEqual(data["details"]["2"]["scan"], {"doc": "no-such"})


class KeyMoves(unittest.TestCase):
    """Task 13: a rebuild of the setup build (edits.follow_rebuild) or a re-key of a stamped record
    (records.rekey_stamped) moves a link's record side (rec_hash, body.rec.key) as #1879 moves its document side, in
    the same transaction, so a person's link still finds its record and a hidden link from the import stays hidden."""

    @classmethod
    def setUpClass(cls):
        robin()

    def made_ref(self, pid, doc_key, key):
        ref = {"type": "event", "key": key}
        return {"h": doccat.rec_hash(db, ref), "rec": ref}

    def listing(self, pid):
        evs = {e["id"]: e for e in served(pid)["events"]}
        return {evs[d["events"][0]]["title"]: d["links"] for d in documents.listing(db, pid)["docs"]}

    def setup_pair(self, pid, visit_key):
        """lone document -> the visit (a person's), and the letter's link from the import to the visit hidden."""
        with dbm.transaction(db):
            doccat.link(db, pid, LONE, {"type": "event", "key": visit_key}, ROBIN["id"], made=False)
            doccat.unlink(db, pid, LETTER, doccat.rec_hash(db, {"type": "event", "key": visit_key}),
                          made=self.made_ref(pid, LETTER, visit_key))

    def check_moved(self, pid, old, new, visit_title):
        h_new = doccat.rec_hash(db, {"type": "event", "key": new})
        rows = {r["doc"]: r for r in doccat.link_rows(db, pid)}
        self.assertEqual((rows[LONE]["rec_hash"], rows[LONE]["rec"]), (h_new, {"type": "event", "key": new}))
        self.assertEqual((rows[LETTER]["rec_hash"], rows[LETTER]["rec"], rows[LETTER]["state"]),
                         (h_new, {"type": "event", "key": new}, "unlinked"))
        self.assertNotIn(doccat.rec_hash(db, {"type": "event", "key": old}), {r["rec_hash"] for r in rows.values()})
        visit = next(e for e in served(pid)["events"] if e["title"] == visit_title)
        got = self.listing(pid)
        self.assertEqual([(x["type"], x.get("id"), x.get("from"), x.get("gone")) for x in got["Scan 0100"]][-1],
                         ("event", visit["id"], None, None), "the person's link names the visit by its id")
        self.assertEqual([x["id"] for x in got["Letter from Dr. Lin"]], [by_key(pid, LETTER)["id"]], "still hidden")

    def test_a_rebuild_moves_the_record_side(self):
        pid = prof.create_profile(db, "Kai (fictional)", owner_id=ROBIN["id"])
        visit = {"id": 3, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit"}   # keyless: a content key
        events = [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Letter from Dr. Lin", "key": LETTER},
                  {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0100", "key": LONE}, visit]
        files = {"letter.pdf": b"%PDF-1.4 a fictional letter", "scan.pdf": b"%PDF-1.4 a fictional scan"}
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "move-build-a"), events, files, {3: {"type": "file", "url": "letter.pdf"}}),
                            origin="build")
        old = edits.content_key("visit", visit["t"], "Dental visit")
        self.assertEqual(edits.key_of(next(e for e in served(pid)["events"] if e["title"] == "Dental visit")), old)
        self.setup_pair(pid, old)
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "move-build-b"), events[:2] + [{**visit, "title": "Dental cleaning"}], files,
                                             {3: {"type": "file", "url": "letter.pdf"}}), origin="build")
        new = edits.content_key("visit", visit["t"], "Dental cleaning")
        self.check_moved(pid, old, new, "Dental cleaning")

    def test_a_rekey_moves_the_record_side(self):
        pid = prof.create_profile(db, "Rio (fictional)", owner_id=ROBIN["id"])
        old, new = "fhir:http://a.example/fhir#req-9|Encounter/v-9", "fhir:Encounter/v-9"
        events = [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Letter from Dr. Lin", "key": LETTER},
                  {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0100", "key": LONE},
                  {"id": 3, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": old}]
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "move-stamped"), events,
                                             {"letter.pdf": b"%PDF-1.4 a fictional letter", "scan.pdf": b"%PDF-1.4 a fictional scan"},
                                             {3: {"type": "file", "url": "letter.pdf"}}))
        self.setup_pair(pid, old)
        dbm.meta_set(db, records.STAMPED_KEYS, "1")
        self.assertGreater(records.rekey_stamped(db), 0)
        self.assertEqual(by_key(pid, new)["title"], "Dental visit")
        self.check_moved(pid, old, new, "Dental visit")

    def test_a_move_onto_a_pair_already_there_leaves_one(self):
        pid = prof.create_profile(db, "Lou (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            for k in ("visit-old", "visit-new"):
                doccat.link(db, pid, LONE, {"type": "event", "key": k}, ROBIN["id"], made=False)
            doccat.move_keys(db, pid, {"visit-old": "visit-new"})
        self.assertEqual([(r["rec_hash"], r["rec"]) for r in doccat.link_rows(db, pid)],
                         [(doccat.rec_hash(db, {"type": "event", "key": "visit-new"}), {"type": "event", "key": "visit-new"})])

    def test_both_sides_move(self):
        pid = prof.create_profile(db, "Max (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            doccat.link(db, pid, "doc-old", {"type": "event", "key": "rec-old"}, ROBIN["id"], made=False)
            doccat.link(db, pid, "doc-old", {"type": "followup", "id": 5}, ROBIN["id"], made=False)   # not an event's: stays
            doccat.move_keys(db, pid, {"doc-old": "doc-new", "rec-old": "rec-new"})
        rows = doccat.link_rows(db, pid)
        self.assertEqual([(r["doc_hash"], r["rec_hash"], r["doc"], r["rec"]) for r in rows],
                         [(doccat.key_hash(db, "doc-new"), doccat.rec_hash(db, {"type": "event", "key": "rec-new"}), "doc-new",
                           {"type": "event", "key": "rec-new"}),
                          (doccat.key_hash(db, "doc-new"), doccat.rec_hash(db, {"type": "followup", "id": 5}), "doc-new",
                           {"type": "followup", "id": 5})])

    def test_left_names_a_row_it_cant_read(self):
        pid = prof.create_profile(db, "Ida (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            doccat.link(db, pid, LONE, {"type": "event", "key": "rec-old"}, ROBIN["id"], made=False)
            bad = db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, ?, ?, 'not sealed', 'linked', 0)",
                             (pid, doccat.key_hash(db, LETTER), doccat.rec_hash(db, {"type": "event", "key": "rec-old"}))).lastrowid
        left = []
        with dbm.transaction(db):
            doccat.move_keys(db, pid, {"rec-old": "rec-new"}, left)
        self.assertEqual(left, [f"document link {bad}"])
        rows = {r["id"]: r["rec_hash"] for r in db.execute("SELECT id, rec_hash FROM doc_links WHERE profile_id=?", (pid,))}
        self.assertEqual(rows[bad], doccat.rec_hash(db, {"type": "event", "key": "rec-old"}), "left as it was")
        self.assertEqual({h for i, h in rows.items() if i != bad}, {doccat.rec_hash(db, {"type": "event", "key": "rec-new"})})
        with self.assertRaises(ValueError):   # without left: raised (its body unreadable)
            with dbm.transaction(db):
                doccat.move_keys(db, pid, {"rec-old": "rec-new"})


class RolledBack(unittest.TestCase):
    """(#1909) What's read through the records' cache inside a change, after its records_rev moved, isn't kept: once the
    change rolls back, the next one (moving the rev by one too) is served from the database, not from what was undone."""
    setUpClass = classmethod(lambda cls: AddLinked.setUpClass.__func__(cls))
    setUp, add, links = AddLinked.setUp, AddLinked.add, AddLinked.links

    def served_texts(self):
        return {f.get("text") for f in json.loads(records.served(db, self.pid)).get("followups") or []}

    def rolled_back(self, begin, end, between=lambda: None):
        before = self.served_texts()
        try:
            begin()
            followups.add(db, self.pid, ROBIN, {"text": "Rolled back", "done": False, "due": "2026-11-20"})   # bumps
            self.assertIn("Rolled back", self.served_texts())   # read at the uncommitted rev
            raise RuntimeError("forced")
        except RuntimeError:
            end()
        between()   # (else no read here: one at the rolled-back rev would put the right records in place of what was kept)
        with dbm.transaction(db):
            followups.add(db, self.pid, ROBIN, {"text": "Next write", "done": False, "due": "2026-11-21"})
        self.assertEqual(self.served_texts(), before | {"Next write"})

    def test_a_transaction_rolled_back(self):
        tx = dbm.transaction(db)
        self.rolled_back(tx.__enter__, lambda: self.assertFalse(tx.__exit__(RuntimeError, RuntimeError("forced"), None)))

    def test_a_transaction_begun_by_hand_rolled_back(self):   # as backup.py's restore begins its own
        def read_again():   # a miss outside a transaction: the ended transaction's note dropped, the entry kept again
            self.assertIn(id(db), dbm._bumped)
            records.forget(self.pid)   # (the rolled-back rev's entry is the one kept from before: a miss asked for)
            entry = records._entry(db, self.pid)
            self.assertNotIn(id(db), dbm._bumped)
            self.assertIs(records._cache.get(self.pid), entry)
        self.rolled_back(lambda: db.execute("BEGIN IMMEDIATE"), lambda: db.execute("ROLLBACK"), read_again)

    def test_a_commit_that_fails(self):
        """COMMIT raising (SQLITE_BUSY, say): the profile's entry is forgotten, and the next write is served right."""
        class Busy:   # the connection, its COMMIT refused (a sqlite3.Connection's execute can't be patched)
            def __init__(self, con):
                self.con = con

            def __getattr__(self, name):
                return getattr(self.con, name)

            def execute(self, sql, *a):
                if sql == "COMMIT":
                    raise dbm.sqlite3.OperationalError("database is locked")
                return self.con.execute(sql, *a)
        before = self.served_texts()
        self.assertIn(self.pid, records._cache)
        busy = Busy(db)
        try:
            with self.assertRaises(dbm.sqlite3.OperationalError):
                with dbm.transaction(busy):
                    followups.add(busy, self.pid, ROBIN, {"text": "Never committed", "done": False, "due": "2026-11-24"})
                    records.served(busy, self.pid)
            self.assertNotIn(self.pid, records._cache)
            self.assertNotIn(id(busy), dbm._bumped)
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")
        with dbm.transaction(db):
            followups.add(db, self.pid, ROBIN, {"text": "Next write", "done": False, "due": "2026-11-25"})
        self.assertEqual(self.served_texts(), before | {"Next write"})

    def test_kept_reads_still_served_from_the_cache(self):
        first = records.served(db, self.pid)
        self.assertIs(records.served(db, self.pid), first)
        with dbm.transaction(db):
            self.assertIs(records.served(db, self.pid), first, "under the write lock, before any change: kept")
            followups.add(db, self.pid, ROBIN, {"text": "Committed", "done": False, "due": "2026-11-22"})
            records.served(db, self.pid)
        after = records.served(db, self.pid)
        self.assertIn("Committed", after.decode())
        self.assertIs(records.served(db, self.pid), after, "kept once committed")

    def test_a_delete_failing_late_on_documents(self):
        """Delete on Documents: the catalogue's links dropped (a bump) and the records read (history.in_use) before
        something later fails; the next follow-up's reply and the listing show what's saved."""
        r = self.add("robin", ["late.pdf"], data=letter_pdf("A fictional letter whose delete fails"),
                     link={"type": "followup", "id": self.fu})
        self.assertEqual(r.status_code, 201, r.text)
        doc = r.json()["added"][0]["doc"]
        rows, links = len(doccat.link_rows(db, self.pid)), self.links(doc)
        self.assertIn({"type": "followup", "id": self.fu}, [{k: x[k] for k in ("type", "id")} for x in links])
        with mock.patch.object(sync, "unapply", side_effect=RuntimeError("forced after in_use")) as late:
            with self.assertRaises(RuntimeError):
                doc_add.delete(db, self.pid, doc, {"id": self.uid["robin"], "username": "robin"})
        self.assertTrue(late.called)
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/followups", headers=H,
                                 json={"text": "After the failed delete", "done": False, "due": "2026-11-23"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIn("After the failed delete", {f.get("text") for f in r.json()["records"].get("followups") or []})
        self.assertEqual(self.links(doc), links)
        self.assertEqual(len(doccat.link_rows(db, self.pid)), rows)


class UndoLinks(unittest.TestCase):
    """(#1897) A Remove of a follow-up, a records request or a medication of the person's own says, in its reply, the
    documents linked to it ("links": [{"doc"}]); its Undo's POST sends them back ("links") and the new row is linked to
    each that's still a document of the profile (doccat.relink): one deleted since, or another profile's, is skipped."""

    @classmethod
    def setUpClass(cls):
        robin()
        stan = db.execute("SELECT id FROM users WHERE username='stan'").fetchone()
        cls.stan = stan["id"] if stan else accounts.create(db, "stan", password=PW)[0]
        cls.pid = prof.create_profile(db, "Kit (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "undo-set"),
                            [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Letter from Dr. Lin", "key": LETTER},
                             {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Scan 0300", "key": LONE}],
                            {"letter.pdf": b"%PDF-1.4 a fictional letter of Kit's", "scan.pdf": b"%PDF-1.4 a fictional scan of Kit's"}))
        cls.stan_pid = prof.create_profile(db, "Stan's third (fictional)", owner_id=cls.stan)
        prof.import_dataset(db, cls.stan_pid, dataset(os.path.join(TMP, "undo-stan-set"),
                            [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Stan's note", "key": LETTER}],
                            {"stan.pdf": b"%PDF-1.4 a fictional note of stan's, kept apart"}))
        (cls.stan_doc,) = (d["doc"] for d in documents.listing(db, cls.stan_pid)["docs"])
        cls.c = TestClient(main.app)
        r = cls.c.post("/api/login", json={"username": "robin", "password": PW}, headers=H)
        assert r.status_code == 200, r.text

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_links WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)
        listed = {d["events"][0]: d["doc"] for d in documents.listing(db, self.pid)["docs"]}
        self.letter_doc, self.lone_doc = (listed[by_key(self.pid, k)["id"]] for k in (LETTER, LONE))

    def kinds(self):
        """(type, the list's address, a new one's fields, the Remove's address of id, the Undo's body from the reply)"""
        base = f"/api/profiles/{self.pid}"
        yield ("followup", f"{base}/followups", {"text": "Book a cleaning", "due": "2026-11-14"},
               lambda i: f"{base}/followups/{i}", lambda j: dict(j["removed"]))
        yield ("request", f"{base}/requests", {"to": "Harbor Dental (fictional)", "sent": "2026-10-01"},
               lambda i: f"{base}/requests/{i}", lambda j: dict(j["removed"]))
        yield ("med", f"{base}/medications/own", {"name": "Ibuprofen", "start": DAY},
               lambda i: f"{base}/medications/own/{i}", lambda j: dict(j["removed"]))

    def make(self, url, fields):
        r = self.c.post(url, headers=H, json=fields)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def link(self, kind, rid, doc):
        r = self.c.post(f"/api/profiles/{self.pid}/documents/{doc}/links", headers=H, json={"rec": {"type": kind, "id": rid}})
        self.assertEqual(r.status_code, 201, r.text)

    def linked(self, kind, rid):
        """the documents listing a link to the record (type, id)"""
        docs = self.c.get(f"/api/profiles/{self.pid}/documents", headers=H).json()["docs"]
        return sorted(d["doc"] for d in docs if any(x["type"] == kind and x.get("id") == rid and not x.get("gone") for x in d["links"]))

    def removed(self, kind, add, fields, one, docs):
        rid = self.make(add, fields)
        for doc in docs:
            self.link(kind, rid, doc)
        r = self.c.delete(one(rid), headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return rid, r.json()

    def test_undo_brings_the_links_back(self):
        for kind, add, fields, one, back in self.kinds():
            with self.subTest(kind):
                docs = sorted([self.letter_doc, self.lone_doc])
                rid, j = self.removed(kind, add, fields, one, docs)
                self.assertEqual(sorted(x["doc"] for x in j["links"]), docs)
                self.assertEqual([x for x in j["links"] if set(x) != {"doc"}], [], "a typed record's links are the person's")
                self.assertEqual(self.linked(kind, rid), [])
                r = self.c.post(add, headers=H, json={**back(j), "links": j["links"]})
                self.assertEqual(r.status_code, 201, r.text)
                new = r.json()["id"]
                self.assertNotEqual(new, rid)
                self.assertEqual(self.linked(kind, new), docs)
                self.assertTrue(all(x["state"] == "linked" for x in db.execute(
                    "SELECT state FROM doc_links WHERE profile_id=? AND rec_hash=?", (self.pid, doccat.rec_hash(db, {"type": kind, "id": new})))))
                self.c.delete(one(new), headers=H)

    def test_a_document_deleted_since_is_skipped(self):
        for kind, add, fields, one, back in self.kinds():
            with self.subTest(kind):
                up = uploads.create(db, self.pid, ROBIN["id"])
                uploads.add_file(db, self.pid, up, "added.pdf", io.BytesIO(letter_pdf(f"A fictional letter for a {kind}, deleted")))
                uploads.finish(db, self.pid, up)
                doc = doc_add.add(db, self.pid, ROBIN, up, ["added.pdf"])["added"][0]["doc"]
                rid, j = self.removed(kind, add, fields, one, [self.lone_doc, doc])
                self.assertEqual(sorted(x["doc"] for x in j["links"]), sorted([self.lone_doc, doc]))
                doc_add.delete(db, self.pid, doc, ROBIN)
                r = self.c.post(add, headers=H, json={**back(j), "links": j["links"]})
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual(self.linked(kind, r.json()["id"]), [self.lone_doc])
                self.c.delete(one(r.json()["id"]), headers=H)

    def test_another_profiles_document_is_ignored(self):
        for kind, add, fields, one, back in self.kinds():
            with self.subTest(kind):
                rows = db.execute("SELECT COUNT(*) FROM doc_links").fetchone()[0]
                r = self.c.post(add, headers=H, json={**fields, "links": [{"doc": self.stan_doc}, {"doc": "no-such-document"}]})
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual(self.linked(kind, r.json()["id"]), [])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_links").fetchone()[0], rows, "nothing written")
                self.c.delete(one(r.json()["id"]), headers=H)

    def test_the_caps_apply(self):
        field = {"followup": "text", "request": "to", "med": "name"}
        ghost = {k: f"Refused {k} 1897 (fictional)" for k in field}
        for kind, add, fields, one, back in self.kinds():
            with self.subTest(kind):
                count = lambda: db.execute(f"SELECT COUNT(*) FROM {doccat._REC_TABLES[kind]} WHERE profile_id=?", (self.pid,)).fetchone()[0]
                n = count()
                with mock.patch.object(doccat, "LINKS_MOST", 0):   # weakened: a cap of none, as a document holding LINKS_MOST
                    r = self.c.post(add, headers=H, json={**fields, field[kind]: ghost[kind], "links": [{"doc": self.lone_doc}]})
                self.assertEqual((r.status_code, r.json()["detail"]), (400, "A document links to at most 0 records."))
                self.assertEqual(count(), n, "the record isn't added either")
                r = self.c.post(add, headers=H, json=fields)   # (review of #1897) the next add's reply: the records as saved
                self.assertEqual(r.status_code, 201, r.text)
                self.assertNotIn(ghost[kind], r.text, "the refused row isn't in the next reply's records")
                self.assertNotIn(ghost[kind], records.served(db, self.pid).decode(), "nor in the records served")
                self.c.delete(one(r.json()["id"]), headers=H)

    def test_relink_reads_no_records(self):
        """(review of #1897) After the add, relink only writes links: no records built from the uncommitted add (the
        plan read them before), however many documents."""
        with dbm.transaction(db):
            plan = doccat.relink_plan(db, self.pid, [self.lone_doc, self.letter_doc, self.stan_doc])
            fu = followups.add(db, self.pid, ROBIN, {"text": "Call back", "done": False, "due": "2026-11-14"})
            with mock.patch.object(records, "_entry", side_effect=AssertionError("records read after the add")):
                self.assertEqual(doccat.relink(db, self.pid, {"type": "followup", "id": fu}, plan, ROBIN["id"]), 2)
        self.assertEqual(self.linked("followup", fu), sorted([self.lone_doc, self.letter_doc]))
        with dbm.transaction(db):
            followups.remove(db, self.pid, fu)

    def test_bad_links_are_refused(self):
        for kind, add, fields, one, back in self.kinds():
            with self.subTest(kind):
                count = lambda: db.execute(f"SELECT COUNT(*) FROM {doccat._REC_TABLES[kind]} WHERE profile_id=?", (self.pid,)).fetchone()[0]
                n = count()
                for links in ([{"doc": 1}], [{"doc": "x" * 65}], [{"doc": self.lone_doc}] * (doccat.RELINK_MOST + 1), "x", [None], [{}]):
                    r = self.c.post(add, headers=H, json={**fields, "links": links})
                    self.assertEqual(r.status_code, 422, (kind, str(links)[:40]))
                self.assertEqual(count(), n, "nothing added")


def clock_day():
    import datetime
    return datetime.date(2026, 11, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
