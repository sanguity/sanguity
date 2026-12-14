#!/usr/bin/env python3
"""Documents linked to records and records to documents (documents 3b, #1766): a record named by a reference and a
keyed hash of it (doccat.rec_hash), a person's link made and taken off, a link the import made hidden and shown again
(doc_links), and every document's links worked out with the records and listed. Fictional data only.

  python3 tests/test_doc_links.py
"""
import contextlib, io, json, os, sys, tempfile, unittest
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
from server import main, medications, ocr, profiles as prof, records  # noqa: E402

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
                          ({"type": "appeal", "id": 1}, "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own or a journal entry."),
                          ({"type": "med", "id": self.records_med_change}, doccat.NO_REC)):   # a change to a record's medication isn't one of your own
            with self.assertRaises(doccat.CatalogError) as r:
                doccat.ref_of(db, self.pid, bad)
            self.assertEqual(str(r.exception), said)
        for bad in ({"type": "bill", "id": 1}, {"type": "plan", "id": 1}, {"type": "request", "id": 1}):   # none in this profile
            with self.assertRaises(doccat.NotFound):
                doccat.ref_of(db, self.pid, bad)
        types = "A record is an event, a bill, a plan year, a follow-up, a records request, a medication of your own or a journal entry."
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

    def test_a_document_or_link_of_nothing(self):
        for key in ("", "  ", None):
            with self.assertRaises(doccat.CatalogError) as r:
                with dbm.transaction(db):
                    doccat.link(db, self.pid, key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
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
        with mock.patch.object(doccat, "LINKS_MOST", 2):
            with dbm.transaction(db):
                doccat.link(db, self.pid, self.doc_key, {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
                doccat.link(db, self.pid, self.doc_key, {"type": "journal", "id": self.jid}, ROBIN["id"], made=False)
            with self.assertRaises(doccat.CatalogError) as r:
                with dbm.transaction(db):
                    doccat.link(db, self.pid, self.doc_key, {"type": "event", "key": "fhir:Encounter/v-1"}, ROBIN["id"], made=False)
            self.assertEqual(str(r.exception), "A document links to at most 2 records.")
            with dbm.transaction(db):   # another document has room
                doccat.link(db, self.pid, "fhir:DocumentReference/fa-1", {"type": "followup", "id": self.fu}, ROBIN["id"], made=False)
        with mock.patch.object(doccat, "PROFILE_LINKS_MOST", 3):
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

    def test_a_profile_with_no_document(self):
        pid = prof.create_profile(db, "Kim (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            followups.add(db, pid, ROBIN, {"text": "Call back", "done": False, "due": "2026-11-14"})
        with mock.patch.object(records, "key_hashes", side_effect=AssertionError("no keyed hash")):
            self.assertEqual(documents.listing(db, pid)["docs"], [])
            self.assertNotIn(doccat.LINKS, json.loads(records.served(db, pid)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
