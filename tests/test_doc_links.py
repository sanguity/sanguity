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

from server import accounts, atrest, config, crypto, db as dbm, doccat, documents, edits, followups, journal, main  # noqa: E402
from server import medications, ocr, profiles as prof, records  # noqa: E402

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
