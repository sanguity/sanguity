#!/usr/bin/env python3
"""The documents' catalogue (documents 3, #1401): schema step DOC-2's doc_catalog (one row a document, found by a keyed
hash of its record's key, so a re-pull or an undo-and-redo keeps it), doc_tags and doc_links (linked records, a later
slice); the catalogue's tags, the Key documents' move into it, and export and restore. Fictional data only.

  python3 tests/test_doc_catalog.py
"""
import base64, contextlib, io, json, os, sqlite3, sys, tempfile, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-doc-catalog-test-")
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

from server import accounts, atrest, config, crypto, db as dbm, doc_add, doccat, documents, edits, export, history, keydocs, main, ocr, pdfdoc  # noqa: E402
from server import manage, profiles as prof, records, settings, uploads  # noqa: E402
from server.importers import fhir  # noqa: E402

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


class Schema(unittest.TestCase):
    """Step DOC-2: the three tables, each a profile's (gone with it), and the Key documents' move marked to run."""

    @classmethod
    def setUpClass(cls):
        cls.pid = prof.create_profile(db, "Robin (fictional)")

    def test_the_tables(self):
        cols = lambda t: {r[1] for r in db.execute(f"PRAGMA table_info({t})")}
        self.assertEqual(cols("doc_catalog"), {"id", "profile_id", "key_hash", "key", "body", "created_by", "created", "changed_by", "changed"})
        self.assertEqual(cols("doc_tags"), {"id", "profile_id", "name", "colour", "created"})
        self.assertEqual(cols("doc_links"), {"id", "profile_id", "doc_hash", "rec_hash", "body", "state", "created_by", "created"})
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertIn("doc_tags_profile", {r[1] for r in db.execute("PRAGMA index_list(doc_tags)")})
        self.assertIn("doc_links_rec", {r[1] for r in db.execute("PRAGMA index_list(doc_links)")})
        db.execute("BEGIN")
        try:
            with self.assertRaises(sqlite3.IntegrityError):   # one row a document
                for _ in range(2):
                    db.execute("INSERT INTO doc_catalog(profile_id, key_hash, key, body, created) VALUES(?, 'h', 'k', 'b', 0)", (self.pid,))
            with self.assertRaises(sqlite3.IntegrityError):   # linked or unlinked, nothing else
                db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, 'd', 'r', 'b', 'gone', 0)", (self.pid,))
            with self.assertRaises(sqlite3.IntegrityError):   # one link a document and record
                for _ in range(2):
                    db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, 'd', 'r', 'b', 'linked', 0)", (self.pid,))
        finally:
            db.execute("ROLLBACK")

    def test_a_profiles_deletion_takes_them(self):
        pid = prof.create_profile(db, "Sam (fictional)")
        db.execute("INSERT INTO doc_catalog(profile_id, key_hash, key, body, created) VALUES(?, 'h1', 'k', 'b', 0)", (pid,))
        db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, 'n', 3, 0)", (pid,))
        db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, 'd', 'r', 'b', 'linked', 0)", (pid,))
        self.assertIn("doc_catalog", prof.profile_tables(db))
        prof.delete_profile(db, pid)
        for t in ("doc_catalog", "doc_tags", "doc_links"):
            self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0], 0, t)

    def test_the_move_is_marked_to_run(self):
        folder = os.path.join(TMP, "fresh")
        os.makedirs(folder)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            dbm.init()   # the schema steps only: nothing of the app's start-up
            fresh = dbm.connect()
            try:
                self.assertEqual(fresh.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
                self.assertEqual(dbm.meta_get(fresh, "keydocs_moved"), "1")
            finally:
                fresh.close()


ROBIN = {}
DAY = "2026-10-14"


def dataset(folder, events, files):
    """A folder as an import reads it: data.json with the events, each holding its file (details of type "file")."""
    os.makedirs(folder, exist_ok=True)
    for name, data in files.items():
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"events": events, "details": {str(e["id"]): {"type": "file", "url": n} for e, n in zip(events, files)},
                   "labs": [], "costs": []}, f)
    return folder


class Catalog(unittest.TestCase):
    """doccat: a body checked (clean) and kept by its record's key (put), and the records carrying it (annotate): each
    record holding a file its document's "doc", a key document's "keyDoc" as before, found again after a re-pull, a
    rename or a re-date, and through a rotation of the data key."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password="harbour lantern pebble crow")[0]
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=ROBIN["id"])
        # two scanned documents from a FHIR server (DocumentReference), of no type a Kind is worked out from
        cls.folder = dataset(os.path.join(TMP, "catalog-set"),
                             [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Advance directive",
                               "key": "fhir:DocumentReference/ad-1"},
                              {"id": 2, "t": DAY + "T10:00:00", "k": "document", "title": "Form attached",
                               "key": "fhir:DocumentReference/fa-1"}],
                             {"directive.pdf": b"%PDF-1.4 a fictional directive", "form.pdf": b"%PDF-1.4 a fictional form"})
        prof.import_dataset(db, cls.pid, cls.folder)
        with dbm.transaction(db):
            cur = db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, ?, 3, 0)", (cls.pid, crypto.enc("Dental")))
        cls.t1 = cur.lastrowid

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_catalog WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    def served(self, title, pid=None):
        return next(e for e in json.loads(records.served(db, pid or self.pid))["events"] if e.get("title") == title)

    def doc(self, title):
        return self.served(title)

    def test_clean(self):
        ok = doccat.clean({"kind": "letter", "from": "  Dr.   Lin ", "tags": [self.t1], "note": "Crown\r\nconfirmed. \u202e", "kept": " blue  folder "}, {self.t1})
        self.assertEqual(ok, {"kind": "letter", "from": "Dr. Lin", "tags": [self.t1], "note": "Crown\nconfirmed.", "kept": "blue folder"})
        self.assertEqual(doccat.clean({"kind": "report"}, set(), {"kind": "key", "keyKind": "poa", "note": "n"}), {"kind": "report", "note": "n"})
        for bad, said in (({"kind": "memo"}, "A document's Kind is one of the list."),
                          ({"kind": "key"}, "A key document is an advance directive, a power of attorney, a POLST, a DNR order, organ donation, or another key document."),
                          ({"from": "x" * 201}, "From is at most 200 characters."), ({"note": "x" * 2001}, "A note is at most 2,000 characters."),
                          ({"tags": [999]}, "That tag isn't one of this profile's."), ({"tags": list(range(51))}, "A document has at most 50 tags.")):
            with self.assertRaises(doccat.CatalogError) as r:
                doccat.clean(bad, set(range(60)) if "tags" in bad and len(bad["tags"]) > 1 else {self.t1})
            self.assertEqual(str(r.exception), said)

    def test_clean_more(self):
        """What the list above doesn't say: Kept at's cap, a key given as None or "" removed, repeats dropped, a
        legal kind kept with Kind "key", and hostile text cleaned, never refused only for being odd."""
        with self.assertRaises(doccat.CatalogError) as r:
            doccat.clean({"kept": "x" * 201}, set())
        self.assertEqual(str(r.exception), "Kept at is at most 200 characters.")
        with self.assertRaises(doccat.CatalogError) as r:
            doccat.clean({"keyKind": "will"}, set(), {"kind": "key", "keyKind": "poa"})
        self.assertEqual(str(r.exception), "A key document is an advance directive, a power of attorney, a POLST, a DNR order, organ donation, or another key document.")
        was = {"kind": "letter", "from": "Dr. Lin", "tags": [1, 2], "note": "n", "filed": False}
        self.assertEqual(doccat.clean({"from": None, "note": "", "tags": [2, 1, 2], "filed": True}, {1, 2}, was),
                         {"kind": "letter", "tags": [2, 1], "filed": True})
        self.assertEqual(doccat.clean({"kind": "key", "keyKind": "dnr"}, set(), {"kind": "letter", "kept": "fridge door"}),
                         {"kind": "key", "keyKind": "dnr", "kept": "fridge door"})
        self.assertEqual(doccat.clean({"kind": "lab"}, set(), {"kind": "key", "keyKind": "dnr"}), {"kind": "lab"})
        self.assertEqual(doccat.clean({"from": "<script>\u200f\r\nDr\u202e Lin</script>", "note": "a  \n\tb\u200b\x00 \n\n"}, set()),
                         {"from": "<script> Dr Lin</script>", "note": "a\nb"})
        self.assertEqual(doccat.clean({"from": " \u202e "}, set(), {"from": "Dr. Lin"}), {}, "nothing left: removed")
        for bad in ({"note": "x" * 10000}, {"from": "x" * 10000}, {"tags": "1"}, {"tags": [True]}, {"kind": 3}):
            with self.assertRaises(doccat.CatalogError):
                doccat.clean(bad, {1})

    def test_put_keeps_it_sealed(self):
        e = self.doc("Advance directive")
        key = edits.key_of(e)
        with dbm.transaction(db):
            rev = db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0]
            doccat.put(db, self.pid, key, {"kind": "letter", "note": "hall desk note"}, ROBIN["id"])
            self.assertGreater(db.execute("SELECT records_rev FROM profiles WHERE id=?", (self.pid,)).fetchone()[0], rev)
        r = db.execute("SELECT * FROM doc_catalog WHERE profile_id=?", (self.pid,)).fetchone()
        self.assertTrue(r["key"].startswith(crypto.FIELD) and r["body"].startswith(crypto.FIELD), "both sealed")
        self.assertNotIn("hall desk", r["body"])
        self.assertNotIn("DocumentReference", r["key"])
        self.assertEqual(r["key_hash"], doccat.key_hash(db, key))
        self.assertNotEqual(r["key_hash"], key)
        self.assertEqual((r["created_by"], r["changed"]), (ROBIN["id"], None))
        with dbm.transaction(db):
            doccat.put(db, self.pid, key, {"kind": "report"}, None)
        self.assertEqual(doccat.row(db, self.pid, key), {"id": r["id"], "key": key, "body": {"kind": "report"}})
        changed = db.execute("SELECT created_by, changed FROM doc_catalog WHERE id=?", (r["id"],)).fetchone()
        self.assertEqual(changed["created_by"], ROBIN["id"])
        self.assertIsNotNone(changed["changed"])
        self.assertEqual(doccat.rows(db, self.pid), {r["key_hash"]: {"kind": "report"}})
        with dbm.transaction(db):
            doccat.put(db, self.pid, key, {}, None)
        self.assertIsNone(doccat.row(db, self.pid, key), "an empty body deletes the row")

    def test_the_records_carry_it(self):
        e = self.doc("Advance directive")
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(e), {"kind": "insurance", "from": "Blue Shield (fictional)", "tags": [self.t1], "filed": True}, ROBIN["id"])
        got = self.served(e["title"])
        self.assertEqual(got["doc"], {"kind": "insurance", "from": "Blue Shield (fictional)", "tags": [self.t1], "filed": True})
        self.assertEqual(json.loads(records.served(db, self.pid))["docTags"], [{"id": self.t1, "name": "Dental", "colour": 3}])
        other = self.served("Form attached")
        self.assertEqual(other["doc"], {"kind": "other", "tags": []})   # no row: its default, nothing written
        self.assertNotIn("keyDoc", got)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_catalog WHERE profile_id=?", (self.pid,)).fetchone()[0], 1)

    def test_a_key_document_is_a_row_of_kind_key(self):
        e = self.doc("Advance directive")
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(e), {"kind": "key", "keyKind": "dnr", "kept": "fridge door", "filed": True}, None)
        got = self.served("Advance directive")
        self.assertEqual((got["keyDoc"], got["doc"]["kind"]), ({"kind": "dnr", "kept": "fridge door"}, "key"))
        self.assertEqual(keydocs.marks(db, self.pid), {edits.key_of(e): {"kind": "dnr", "kept": "fridge door"}})
        self.assertEqual([x["line"] for x in keydocs.on_card(json.loads(records.served(db, self.pid)))],
                         ["DNR order: on file (kept at fridge door)"], "the card says what it said of a mark")

    def test_a_repull_keeps_the_catalogue(self):
        e = self.doc("Advance directive")
        body = {"kind": "insurance", "from": "Blue Shield (fictional)", "tags": [self.t1], "note": "Card on file.", "kept": "blue folder", "filed": False}
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(e), body, None)
        prof.import_dataset(db, self.pid, self.folder)   # a re-pull: every import replaced
        again = self.doc("Advance directive")
        self.assertNotEqual(again["id"], e["id"], "a new event id")
        self.assertEqual(again["doc"], body)
        self.assertEqual(self.doc("Form attached")["doc"], {"kind": "other", "tags": []})

    def test_a_renamed_keyless_document_keeps_it(self):   # #1190
        pid = prof.create_profile(db, "Sam (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "keyless-set"),
                                             [{"id": 1, "t": DAY + "T13:00:00", "k": "document", "title": "Scan 0042"}],
                                             {"scan.pdf": b"%PDF-1.4 a fictional scan"}))
        e = self.served("Scan 0042", pid)
        self.assertNotIn("key", e, "no source key")
        body = {"kind": "letter", "from": "Dr. Lin (fictional)", "note": "Typed in.", "filed": True}
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(e), body, None)
        with dbm.transaction(db):
            edits.add(db, pid, ROBIN["id"], "rename", e["id"], title="Referral letter")
            records._bump(db, pid)
        self.assertEqual(self.served("Referral letter", pid)["doc"], {**body, "tags": []})
        with dbm.transaction(db):
            edits.add(db, pid, ROBIN["id"], "date", e["id"], t=DAY + "T08:00")
            records._bump(db, pid)
        self.assertEqual(self.served("Referral letter", pid)["doc"], {**body, "tags": []})

    def test_listing_says_the_catalogues_kind(self):
        e = self.doc("Advance directive")
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(e), {"kind": "insurance"}, None)
        kinds = {d["events"][0]: d["kind"] for d in documents.listing(db, self.pid)["docs"]}
        self.assertEqual(kinds, {e["id"]: "insurance", self.doc("Form attached")["id"]: "other"})

    def test_one_file_two_records_the_first_records(self):
        """(lead ruling F3) a file two records link to: the row of the first (lowest id) gives both their doc; a row of
        the other's key isn't the document's."""
        pid = prof.create_profile(db, "Lee (fictional)", owner_id=ROBIN["id"])
        folder = dataset(os.path.join(TMP, "two-set"),
                         [{"id": 1, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": "fhir:Encounter/v-1"},
                          {"id": 2, "t": DAY + "T09:30:00", "k": "letter", "title": "Visit letter", "key": "fhir:DocumentReference/l-1"}],
                         {"letter.pdf": b"%PDF-1.4 a fictional letter"})
        with open(os.path.join(folder, "data.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["details"]["2"] = dict(data["details"]["1"])   # the same file, on both
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        prof.import_dataset(db, pid, folder)
        visit, letter = self.served("Dental visit", pid), self.served("Visit letter", pid)
        self.assertLess(visit["id"], letter["id"])
        self.assertEqual(visit["doc"], letter["doc"])
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(letter), {"kind": "insurance"}, None)
        self.assertEqual(self.served("Visit letter", pid)["doc"]["kind"], self.served("Dental visit", pid)["doc"]["kind"])
        self.assertNotEqual(self.served("Visit letter", pid)["doc"]["kind"], "insurance", "the second record's row isn't the document's")
        with dbm.transaction(db):   # (final review, Important 1) nor is its mark: no record gets a keyDoc from it
            doccat.put(db, pid, edits.key_of(letter), {"kind": "key", "keyKind": "dnr"}, None)
        self.assertEqual([("keyDoc" in self.served(t, pid)) for t in ("Dental visit", "Visit letter")], [False, False])
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(visit), {"kind": "lab", "note": "Bitewing films."}, None)
        want = {"kind": "lab", "note": "Bitewing films.", "tags": []}
        self.assertEqual((self.served("Dental visit", pid)["doc"], self.served("Visit letter", pid)["doc"]), (want, want))
        self.assertEqual([d["kind"] for d in documents.listing(db, pid)["docs"]], ["lab"])

    def test_a_key_rotation_keeps_the_catalogue(self):   # (spec 5.6; lead ruling F14)
        e = self.doc("Advance directive")
        key = edits.key_of(e)
        with dbm.transaction(db):
            doccat.put(db, self.pid, key, {"kind": "letter", "from": "Dr. Lin (fictional)", "tags": [self.t1], "filed": True}, None)
        before = (db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,)).fetchone(), self.served(e["title"])["doc"])
        crypto.add_key(config.KEY_FILE); crypto.keyring.reset(); crypto.keyring.load()
        atrest.seal_everything(db)
        after = db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,)).fetchone()
        self.assertNotEqual(after["body"], before[0]["body"], "sealed again under the new key")
        self.assertEqual(after["key_hash"], before[0]["key_hash"])
        self.assertEqual(doccat.key_hash(db, key), before[0]["key_hash"], "the key still finds it")
        self.assertEqual(doccat.row(db, self.pid, key)["body"], {"kind": "letter", "from": "Dr. Lin (fictional)", "tags": [self.t1], "filed": True})
        with dbm.transaction(db):
            records._bump(db, self.pid)
        self.assertEqual(self.served(e["title"])["doc"], before[1])
        self.assertEqual(doccat.tags(db, self.pid), [{"id": self.t1, "name": "Dental", "colour": 3}])

    def test_a_rebuild_moves_the_row_with_the_corrections(self):   # #1879
        """A rebuild of the setup build that retitles a keyless document moves its corrections to its new content key
        (edits.follow_rebuild); its catalogue row moves with them, so it keeps its Kind, From, tags, note and Kept at."""
        pid = prof.create_profile(db, "Kim (fictional)", owner_id=ROBIN["id"])
        scan = {"id": 1, "t": DAY + "T14:00:00", "k": "document", "title": "Scan 0100"}
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "build-a"), [scan], {"scan.pdf": b"%PDF-1.4 a fictional scan"}),
                            origin="build")
        e = self.served("Scan 0100", pid)
        body = {"kind": "letter", "from": "Dr. Lin (fictional)", "tags": [], "note": "Typed in.", "kept": "blue folder", "filed": True}
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(e), body, None)
            edits.add(db, pid, ROBIN["id"], "rename", e["id"], title="Referral letter")
            records._bump(db, pid)
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "build-b"), [{**scan, "title": "Scan 0100 (rebuilt)"}],
                                             {"scan.pdf": b"%PDF-1.4 a fictional scan"}), origin="build")
        again = self.served("Referral letter", pid)   # the correction followed it
        self.assertEqual(again["doc"], body)
        self.assertIsNone(doccat.row(db, pid, edits.key_of(e)), "nothing left under the old key")
        now = edits.content_key("document", scan["t"], "Scan 0100 (rebuilt)")   # its new key, as imported
        self.assertNotEqual(now, edits.key_of(e))
        self.assertEqual(doccat.row(db, pid, now)["body"], body)

    def test_a_rekey_moves_the_row_with_the_corrections(self):   # #1879
        """records.rekey_stamped keys a record saved before #1022 by its stable source, moving its corrections; its
        catalogue row moves with them."""
        pid = prof.create_profile(db, "Ari (fictional)", owner_id=ROBIN["id"])
        stamped = "fhir:http://a.example/fhir#req-7|DocumentReference/dr-7"
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "stamped-set"),
                                             [{"id": 1, "t": DAY + "T15:00:00", "k": "document", "title": "Discharge papers", "key": stamped}],
                                             {"papers.pdf": b"%PDF-1.4 fictional papers"}))
        e = self.served("Discharge papers", pid)
        self.assertEqual(edits.key_of(e), stamped)
        body = {"kind": "report", "from": "General Hospital (fictional)", "tags": [], "note": "Two pages.", "kept": "drawer", "filed": True}
        with dbm.transaction(db):
            doccat.put(db, pid, stamped, body, None)
            edits.add(db, pid, ROBIN["id"], "rename", e["id"], title="Discharge summary")
            records._bump(db, pid)
        dbm.meta_set(db, records.STAMPED_KEYS, "1")
        self.assertGreater(records.rekey_stamped(db), 0)
        again = self.served("Discharge summary", pid)   # the correction followed it
        self.assertEqual(edits.key_of(again), "fhir:DocumentReference/dr-7")
        self.assertEqual(again["doc"], body)
        self.assertIsNone(doccat.row(db, pid, stamped), "nothing left under the old key")
        r = db.execute("SELECT key FROM doc_catalog WHERE profile_id=?", (pid,)).fetchone()
        self.assertTrue(r["key"].startswith(crypto.FIELD), "the moved key sealed")
        self.assertEqual(crypto.dec(r["key"]), "fhir:DocumentReference/dr-7")
    def test_a_move_onto_a_row_already_there_leaves_no_orphan(self):   # #1879 (review)
        """A row (and a link) already under the record's new key wins; the one under the old key is deleted, so it isn't
        counted among the tags or key documents nor carried by Export everything."""
        pid = prof.create_profile(db, "Noa (fictional)", owner_id=ROBIN["id"])
        stamped, plain = "fhir:http://a.example/fhir#req-8|DocumentReference/dr-8", "fhir:DocumentReference/dr-8"
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "clash-set"),
                                             [{"id": 1, "t": DAY + "T16:00:00", "k": "document", "title": "Referral", "key": stamped}],
                                             {"referral.pdf": b"%PDF-1.4 a fictional referral"}))
        newer = {"kind": "letter", "note": "The newer row.", "filed": True}
        h = records.key_hashes(db, [stamped, plain])
        with dbm.transaction(db):
            doccat.put(db, pid, stamped, {"kind": "key", "keyKind": "dnr", "note": "The old row.", "filed": True}, None)
            doccat.put(db, pid, plain, newer, None)
            for doc in (stamped, plain):
                db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created) VALUES(?, ?, 'r1', ?, 'linked', 0)",
                           (pid, h[doc], records._enc({"doc": doc, "rec": "r1"})))
        dbm.meta_set(db, records.STAMPED_KEYS, "1")
        self.assertGreater(records.rekey_stamped(db), 0)
        self.assertEqual(doccat.rows(db, pid), {h[plain]: newer}, "the newer row wins, the old one gone")
        self.assertEqual(self.served("Referral", pid)["doc"], {**newer, "tags": []})
        links = [(r["doc_hash"], records._dec(r["body"])) for r in db.execute("SELECT doc_hash, body FROM doc_links WHERE profile_id=?", (pid,))]
        self.assertEqual(links, [(h[plain], {"doc": plain, "rec": "r1"})])

H = {"X-Sanguity": "1"}
# (lead ruling F2) the emergency card's suggestions for Move's two marks, read on dev at d1a531fe (before the catalogue),
# where they were the keyDocs setting's: the card must say exactly this once they're the catalogue's
CARD_BEFORE = [{"key": "649a4f55a8bf6441", "section": "documents", "text": "Advance directive or living will: on file (kept at hall desk)", "from": "records", "new": False},
               {"key": "ff83ed6c001aa902", "section": "documents", "text": "Healthcare power of attorney: on file", "from": "records", "new": False}]


def old_marks(db_, pid, marks):
    """A keyDocs setting as one made before DOC-2 left it: written as the setting's row, not through settings.put, which
    moves a mark into the catalogue at once since (lead ruling F18)."""
    text = json.dumps(marks, separators=(",", ":"), ensure_ascii=False)
    db_.execute("""INSERT INTO settings(key, profile_id, user_id, value, sealed, changed) VALUES('keyDocs', ?, NULL, NULL, ?, 0)
                   ON CONFLICT(key, IFNULL(profile_id, 0), IFNULL(user_id, 0)) DO UPDATE SET sealed=excluded.sealed""",
                (pid, crypto.enc(text)))


class Move(unittest.TestCase):
    """(Task 4) Key documents move into the catalogue: once, at start-up and before a manage command that checks the key,
    each profile's keyDocs setting becomes rows of Kind "key" (filed) and is emptied; a row already there is left as
    it is (spec 5.1); the emergency card says what it said before. A mark stored as a setting since (an old page, a
    settings import, a restore) is moved as it's stored."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password="harbour lantern pebble crow")[0]
        cls.pid = prof.create_profile(db, "Ari (fictional)", owner_id=ROBIN["id"])
        cls.folder = dataset(os.path.join(TMP, "move-set"),
                             [{"id": 1, "t": DAY + "T09:00:00", "k": "document", "title": "Advance directive",
                               "key": "fhir:DocumentReference/ad-2"},
                              {"id": 2, "t": DAY + "T10:00:00", "k": "document", "title": "Power of attorney",
                               "key": "fhir:DocumentReference/poa-2"}],
                             {"directive.pdf": b"%PDF-1.4 a fictional directive", "poa.pdf": b"%PDF-1.4 a fictional power of attorney"})
        prof.import_dataset(db, cls.pid, cls.folder)
        with dbm.transaction(db):
            cls.t1 = db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, ?, 5, 0)", (cls.pid, crypto.enc("Legal"))).lastrowid
        cls.c = TestClient(main.app, base_url="http://testserver")
        assert cls.c.post("/api/login", json={"username": "robin", "password": "harbour lantern pebble crow"}, headers=H).status_code == 200

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_catalog WHERE profile_id=?", (self.pid,))
            db.execute("DELETE FROM settings WHERE key='keyDocs' AND profile_id=?", (self.pid,))
            records._bump(db, self.pid)
        dbm.meta_set(db, doccat.MOVE, None)

    def doc(self, title):
        return next(e for e in json.loads(records.served(db, self.pid))["events"] if e.get("title") == title)

    def bodies(self):
        return {crypto.dec(r["key"]): json.loads(crypto.dec(r["body"]))
                for r in db.execute("SELECT key, body FROM doc_catalog WHERE profile_id=?", (self.pid,))}

    def test_marks_move_and_the_card_says_the_same(self):
        e1, e2 = self.doc("Advance directive"), self.doc("Power of attorney")
        marks = {edits.key_of(e1): {"kind": "advance_directive", "kept": "hall desk"}, edits.key_of(e2): {"kind": "poa", "kept": ""}}
        with dbm.transaction(db):
            old_marks(db, self.pid, marks)
            records._bump(db, self.pid)
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 2)
        self.assertIsNone(dbm.meta_get(db, doccat.MOVE))
        self.assertEqual(settings.stored(db, "profile", self.pid)["keyDocs"], {})
        self.assertEqual(self.bodies(), {edits.key_of(e1): {"kind": "key", "keyKind": "advance_directive", "kept": "hall desk", "filed": True},
                                         edits.key_of(e2): {"kind": "key", "keyKind": "poa", "filed": True}})
        self.assertEqual(keydocs.on_card(json.loads(records.served(db, self.pid))),
                         [{"kind": "advance_directive", "kept": "hall desk", "line": "Advance directive or living will: on file (kept at hall desk)"},
                          {"kind": "poa", "kept": "", "line": "Healthcare power of attorney: on file"}])
        self.assertEqual(self.c.get(f"/api/profiles/{self.pid}/emergency").json()["suggestions"], CARD_BEFORE,
                         "the card's suggestions as on dev before the move")

    def test_twice_moves_nothing_more(self):
        e1, e2 = self.doc("Advance directive"), self.doc("Power of attorney")
        with dbm.transaction(db):
            old_marks(db, self.pid, {edits.key_of(e1): {"kind": "dnr", "kept": "fridge door"}})
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 1)
        rows = lambda: db.execute("SELECT key_hash, key, body, created, changed FROM doc_catalog WHERE profile_id=? ORDER BY id", (self.pid,)).fetchall()
        before = [tuple(r) for r in rows()]
        dbm.meta_set(db, doccat.MOVE, "1")   # (a marker set again, the setting {} since the move)
        self.assertEqual(doccat.move_keydocs(db), 0)
        self.assertEqual([tuple(r) for r in rows()], before, "rows unchanged")
        # (lead ruling F5+F6, spec 5.1) a key with a row already: the row is left exactly as it is, its tags kept
        insurance = {"kind": "insurance", "from": "Blue Shield (fictional)", "tags": [self.t1], "filed": True}
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(e2), insurance, None)
            old_marks(db, self.pid, {edits.key_of(e2): {"kind": "poa", "kept": "safe"}})
        before = [tuple(r) for r in rows()]
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 0)
        self.assertEqual([tuple(r) for r in rows()], before, "the insurance row as it was")
        self.assertEqual(self.bodies()[edits.key_of(e2)], insurance)
        self.assertEqual(settings.stored(db, "profile", self.pid)["keyDocs"], {}, "the setting emptied all the same")
        self.assertNotIn("keyDoc", self.doc("Power of attorney"))

    def test_a_backup_from_before_moves_at_start(self):
        folder = os.path.join(TMP, "at-64")
        os.makedirs(folder)
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            old = dbm.connect()
            try:
                with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:64]):   # weakened: a database (a backup) from before DOC-2, so the start-up move is checked
                    dbm.upgrade(old)
                self.assertEqual(old.execute("PRAGMA user_version").fetchone()[0], 64)
                pid = old.execute("INSERT INTO profiles(name, created) VALUES('Sky (fictional)', 0)").lastrowid
                with dbm.transaction(old):
                    old_marks(old, pid, {"fhir:DocumentReference/ad-9": {"kind": "organ", "kept": "wallet"}})
            finally:
                old.close()
            dbm.init()   # the app's start: DOC-2, then the move
            fresh = dbm.connect()
            try:
                self.assertEqual(dbm.meta_get(fresh, doccat.MOVE), "1", "marked to run")
                self.assertEqual(doccat.move_keydocs(fresh), 1)
                self.assertIsNone(dbm.meta_get(fresh, doccat.MOVE))
                self.assertEqual(doccat.row(fresh, pid, "fhir:DocumentReference/ad-9")["body"],
                                 {"kind": "key", "keyKind": "organ", "kept": "wallet", "filed": True})
                self.assertEqual(settings.stored(fresh, "profile", pid)["keyDocs"], {})
            finally:
                fresh.close()

    def test_a_setting_that_cant_be_read_is_left(self):
        e1 = self.doc("Advance directive")
        with dbm.transaction(db):
            old_marks(db, self.pid, {edits.key_of(e1): {"kind": "will", "kept": ""}})   # no kind of the list
        dbm.meta_set(db, doccat.MOVE, "1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(doccat.move_keydocs(db), 0)
        self.assertIn(f"profile {self.pid}", out.getvalue())
        self.assertNotIn("will", out.getvalue(), "never what it says")
        self.assertIsNone(dbm.meta_get(db, doccat.MOVE), "once")
        self.assertEqual(self.bodies(), {})
        self.assertIsNotNone(db.execute("SELECT 1 FROM settings WHERE key='keyDocs' AND profile_id=?", (self.pid,)).fetchone(), "left")

    def test_one_profiles_failure_leaves_it_whole_and_moves_the_rest(self):   # (final review) a savepoint a profile
        e1, e2 = self.doc("Advance directive"), self.doc("Power of attorney")
        other = prof.create_profile(db, "Bo (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            old_marks(db, self.pid, {edits.key_of(e1): {"kind": "dnr", "kept": ""}, edits.key_of(e2): {"kind": "poa", "kept": ""}})
            old_marks(db, other, {"fhir:DocumentReference/bo-1": {"kind": "organ", "kept": ""}})
        real = doccat.put

        def half(db_, pid, key, body, by):   # the first row written, then a fault nobody foresaw
            real(db_, pid, key, body, by)
            if pid == self.pid:
                raise RuntimeError("a fictional fault holding Advance directive")
        dbm.meta_set(db, doccat.MOVE, "1")
        out = io.StringIO()
        with mock.patch.object(doccat, "put", half), contextlib.redirect_stdout(out):  # weakened: put fails half-way so the move's savepoint is checked; nothing checked is skipped
            self.assertEqual(doccat.move_keydocs(db), 1)
        self.assertIn(f"profile {self.pid}", out.getvalue())
        self.assertIn("RuntimeError", out.getvalue())
        self.assertNotIn("Advance directive", out.getvalue(), "the type only")
        self.assertEqual(self.bodies(), {}, "no half of a move")
        self.assertIsNotNone(db.execute("SELECT 1 FROM settings WHERE key='keyDocs' AND profile_id=?", (self.pid,)).fetchone(), "left")
        self.assertEqual(doccat.row(db, other, "fhir:DocumentReference/bo-1")["body"], {"kind": "key", "keyKind": "organ", "filed": True})
        self.assertIsNone(dbm.meta_get(db, doccat.MOVE))

    def test_manage_moves_first(self):
        e1 = self.doc("Advance directive")
        with dbm.transaction(db):
            old_marks(db, self.pid, {edits.key_of(e1): {"kind": "polst", "kept": ""}})
        dbm.meta_set(db, doccat.MOVE, "1")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            manage.run(["list"])   # (lead ruling F17) checks no key: nothing sealed is read
        self.assertEqual(dbm.meta_get(db, doccat.MOVE), "1")
        self.assertEqual(self.bodies(), {})
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            manage.run(["create-profile", "Fictional", "robin"])   # one that checks the key moves first
        self.assertIsNone(dbm.meta_get(db, doccat.MOVE))
        self.assertEqual(self.bodies(), {edits.key_of(e1): {"kind": "key", "keyKind": "polst", "filed": True}})
        self.assertIn("Moved the key document marks of the profiles into the documents' catalogue (1).", err.getvalue())

    def test_a_mark_put_as_a_setting_lands_in_the_catalogue(self):   # (lead ruling F18) an old page, an API client
        e1 = self.doc("Advance directive")
        r = self.c.put(f"/api/profiles/{self.pid}/settings/keyDocs", json={"value": {edits.key_of(e1): {"kind": "dnr", "kept": "fridge door"}}}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.bodies(), {edits.key_of(e1): {"kind": "key", "keyKind": "dnr", "kept": "fridge door", "filed": True}})
        self.assertEqual(settings.stored(db, "profile", self.pid)["keyDocs"], {})
        self.assertEqual(self.doc("Advance directive")["keyDoc"], {"kind": "dnr", "kept": "fridge door"})
        self.assertEqual(self.c.put(f"/api/profiles/{self.pid}/settings/keyDocs", json={"value": {}}, headers=H).status_code, 200)
        self.assertEqual(self.doc("Advance directive")["keyDoc"], {"kind": "dnr", "kept": "fridge door"}, "an empty setting takes nothing")
        # the setting held at most 100 marks; emptied by each move, it can't make more key documents than that a PUT at a time
        many = lambda n, at: {f"fhir:DocumentReference/gone-{at + i}": {"kind": "other", "kept": ""} for i in range(n)}
        self.assertEqual(self.c.put(f"/api/profiles/{self.pid}/settings/keyDocs", json={"value": many(99, 0)}, headers=H).status_code, 200)
        r = self.c.put(f"/api/profiles/{self.pid}/settings/keyDocs", json={"value": many(1, 99)}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "At most 100 key documents."))
        self.assertEqual(len(self.bodies()), 100, "nothing of the refused one written")

    def test_a_keyless_mark_under_its_shown_key_moves_under_its_records_key(self):   # (Task 3 review)
        """A mark of a keyless record kept under the content key it's shown by (a marked_keys extra: renamed since) moves
        under the key its record was stored with (edits.key_of), the one a Delete takes the row by."""
        pid = prof.create_profile(db, "Jo (fictional)", owner_id=ROBIN["id"])
        built = {"events": [{"id": 1, "t": DAY + "T13:00:00", "k": "document", "title": "Scan 0042"}], "details": {}, "labs": [], "costs": []}
        with dbm.transaction(db):
            records.store(db, pid, built, "build")
            stored = next(e for e in json.loads(records.served(db, pid))["events"] if e.get("title") == "Scan 0042")
            edits.add(db, pid, ROBIN["id"], "rename", stored["id"], title="Living will")
        shown = next(e for e in json.loads(records.served(db, pid))["events"] if e.get("id") == stored["id"])
        self.assertEqual(shown["title"], "Living will")
        shown_key = edits.content_key(shown["k"], shown["t"], shown["title"])
        self.assertNotEqual(shown_key, edits.key_of(stored))
        with dbm.transaction(db):
            old_marks(db, pid, {shown_key: {"kind": "advance_directive", "kept": ""}})
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 1)
        self.assertIsNone(doccat.row(db, pid, shown_key))
        self.assertEqual(doccat.row(db, pid, edits.key_of(stored))["body"], {"kind": "key", "keyKind": "advance_directive", "filed": True})
        self.assertEqual(next(e for e in json.loads(records.served(db, pid))["events"] if e.get("id") == stored["id"])["keyDoc"],
                         {"kind": "advance_directive", "kept": ""})


def letter(words):
    """A one-page fictional letter, its bytes its own."""
    d = pdfdoc.Document(title="A fictional letter")
    d.page().text(50, 740, words, size=12)
    return d.output()


class Inbox(unittest.TestCase):
    """(Task 3) a document added on the Documents page waits in the Inbox: its catalogue row {kind: other, filed:
    false} under its record's key; deleting it takes that row, in the undo's own transaction (lead ruling F15)."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password="harbour lantern pebble crow")[0]
        cls.who = {"id": ROBIN["id"], "username": "robin"}
        cls.pid = prof.create_profile(db, "Kai (fictional)", owner_id=ROBIN["id"])

    def send(self, name, data):
        up = uploads.create(db, self.pid, ROBIN["id"])
        uploads.add_file(db, self.pid, up, name, io.BytesIO(data))
        uploads.finish(db, self.pid, up)
        return doc_add.add(db, self.pid, self.who, up, [name])["added"][0]

    def served_id(self, eid):
        return next(e for e in json.loads(records.served(db, self.pid))["events"] if e.get("id") == eid)

    def count(self):
        return db.execute("SELECT COUNT(*) FROM doc_catalog WHERE profile_id=?", (self.pid,)).fetchone()[0]

    def test_an_add_waits_in_the_inbox(self):
        added = self.send("inbox.pdf", letter("A fictional letter waiting in the inbox"))
        got = self.served_id(added["event"])
        self.assertEqual(got["doc"], {"kind": "other", "filed": False, "tags": []})
        r = db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,)).fetchall()
        self.assertTrue(any(x["key_hash"] == doccat.key_hash(db, edits.key_of(got)) for x in r), "under its record's key")
        self.assertTrue(all(x["body"].startswith(crypto.FIELD) for x in r), "sealed")
        self.assertEqual({d["doc"]: d["kind"] for d in documents.listing(db, self.pid)["docs"]}[added["doc"]], "other")

    def test_delete_takes_its_row(self):
        before = self.count()
        added = self.send("gone.pdf", letter("A fictional letter to be deleted"))
        self.assertEqual(self.count(), before + 1)
        self.assertEqual(doc_add.delete(db, self.pid, added["doc"], self.who), {"deleted": added["doc"]})
        self.assertEqual(self.count(), before)

    def test_a_delete_that_fails_keeps_its_row(self):   # (lead ruling F15) the row goes in the undo's transaction
        added = self.send("kept.pdf", letter("A fictional letter whose delete fails"))
        before = self.count()
        with mock.patch.object(records, "drop", side_effect=RuntimeError("fictional failure after the check")):  # weakened: a fictional failure after the check, so the rollback is checked
            with self.assertRaises(RuntimeError):
                doc_add.delete(db, self.pid, added["doc"], self.who)
        self.assertEqual(self.count(), before)
        self.assertEqual(self.served_id(added["event"])["doc"], {"kind": "other", "filed": False, "tags": []})
        real = doc_add._deletable
        calls = []

        def refused_under_the_lock(db_, pid, doc):   # deletable when asked first, refused when asked again under the lock
            calls.append(doc)
            return real(db_, pid, doc) if len(calls) == 1 else doc_add.Refused(doc_add.LINKED_WORDS, 409)
        with mock.patch.object(doc_add, "_deletable", refused_under_the_lock):  # weakened: the real _deletable refused under the lock, to race the delete
            with self.assertRaises(doc_add.Refused):
                doc_add.delete(db, self.pid, added["doc"], self.who)
        self.assertEqual(self.count(), before)

    def test_an_import_undone_from_history_keeps_its_row(self):   # only a Delete takes it; an undo-and-redo keeps it
        added = self.send("undone.pdf", letter("A fictional letter undone from the history"))
        before = self.count()
        history.undo(db, self.pid, added["import"], self.who)
        self.assertEqual(self.count(), before)


def bundle_with_types(*types):
    """A FHIR bundle of DocumentReferences, each of a LOINC type (code, display) and a file of its own."""
    folder = tempfile.mkdtemp(dir=TMP)
    entries = []
    for i, (code, display) in enumerate(types, 1):
        with open(os.path.join(folder, f"doc{i}.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 a fictional document " + str(i).encode())
        entries.append({"resource": {"resourceType": "DocumentReference", "id": f"dt-{i}", "status": "current",
                                     "date": f"2026-03-0{i}", "description": display,
                                     "type": {"coding": [{"system": "urn:oid:2.16.840.1.113883.6.1", "code": "00000-0"},
                                                         {"system": "http://loinc.org", "code": code, "display": display}]},
                                     "content": [{"attachment": {"contentType": "application/pdf", "url": f"doc{i}.pdf"}}]}})
    with open(os.path.join(folder, "bundle.json"), "w", encoding="utf-8") as f:
        json.dump({"resourceType": "Bundle", "type": "collection", "entry": entries}, f)
    return {name: os.path.join(folder, name) for name in os.listdir(folder)}


class Kinds(unittest.TestCase):
    """(Task 3) a FHIR document keeps its LOINC type (details' "docType"), and four of them give a Kind; (lead ruling
    F3, narrowed) a document's Kind is worked out from the record its title is."""

    def test_a_fhir_document_keeps_its_type(self):
        data = fhir.parse(bundle_with_types(("11502-2", "Lab report scan"), ("57133-1", "Referral letter"), ("99999-9", "Other")))["data"]
        details = {str(k): d for k, d in data["details"].items()}   # as data.json holds them
        files = sorted((e["t"], details[str(e["id"])]) for e in data["events"] if (details.get(str(e["id"])) or {}).get("type") == "file")
        self.assertEqual([d.get("docType") for _, d in files], ["11502-2", "57133-1", "99999-9"])
        self.assertEqual([documents.default_kind({"k": "document"}, set(), t) for t in ("11502-2", "57133-1", "57833-6", "59284-0", "99999-9")],
                         ["lab", "referral", "rx", "form", "other"])
        self.assertEqual(documents.DOC_TYPES, {"11502-2": "lab", "57133-1": "referral", "57833-6": "rx", "59284-0": "form"})

    def test_no_loinc_type_no_doctype(self):
        folder = tempfile.mkdtemp(dir=TMP)
        with open(os.path.join(folder, "a.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 a fictional untyped document")
        with open(os.path.join(folder, "DocumentReference-u1.json"), "w", encoding="utf-8") as f:
            json.dump({"resourceType": "DocumentReference", "id": "u1", "status": "current", "date": "2026-03-01",
                       "type": {"text": "Scan", "coding": [{"system": "urn:oid:2.16.840.1.113883.6.1", "code": "11502-2"}]},
                       "content": [{"attachment": {"contentType": "application/pdf", "url": "a.pdf"}}]}, f)
        data = fhir.parse({n: os.path.join(folder, n) for n in os.listdir(folder)})["data"]
        files = [d for d in data["details"].values() if d.get("type") == "file"]
        self.assertEqual(len(files), 1)
        self.assertNotIn("docType", files[0])

    def test_a_key_bill_or_lab_pdf_comes_before_the_type(self):
        self.assertEqual(documents.default_kind({"k": "document", "keyDoc": {"kind": "dnr"}}, set(), "11502-2"), "key")
        self.assertEqual(documents.default_kind({"k": "document", "id": 7}, {7}, "57133-1"), "bill")
        self.assertEqual(documents.default_kind({"k": "document", "key": "pdf-labs:file:x"}, set(), "57133-1"), "lab")
        self.assertEqual(documents.default_kind({"k": "letter"}, set(), "59284-0"), "form")
        self.assertEqual(documents.default_kind({"k": "letter"}, set(), None), "letter")

    def test_imported_the_kind_is_its_types(self):
        pid = prof.create_profile(db, "Ari (fictional)")
        files = bundle_with_types(("57833-6", "Prescription scan"))
        folder = os.path.dirname(next(iter(files.values())))
        out = fhir.parse(files)
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(out["data"], f)
        prof.import_dataset(db, pid, folder)
        self.assertEqual([d["kind"] for d in documents.listing(db, pid)["docs"]], ["rx"])
        e = next(e for e in json.loads(records.served(db, pid))["events"] if e.get("title") == "Prescription scan")
        self.assertEqual(e["doc"], {"kind": "rx", "tags": []})

    def test_the_kind_is_the_titled_records(self):
        """(lead ruling F3, narrowed) an untitled visit (id 1) and a titled letter (id 2) holding one file: the listing's
        title and Kind both the letter's; a row of the first record's still gives the Kind."""
        pid = prof.create_profile(db, "Noa (fictional)", owner_id=ROBIN.get("id"))
        folder = dataset(os.path.join(TMP, "untitled-set"),
                         [{"id": 1, "t": DAY + "T09:00:00", "k": "visit", "title": "", "key": "fhir:Encounter/u-1"},
                          {"id": 2, "t": DAY + "T09:30:00", "k": "letter", "title": "Visit letter", "key": "fhir:DocumentReference/u-2"}],
                         {"visit-letter.pdf": b"%PDF-1.4 a fictional visit letter"})
        with open(os.path.join(folder, "data.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["details"]["2"] = dict(data["details"]["1"])
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        prof.import_dataset(db, pid, folder)
        (listed,) = records.document_list(db, pid)[1].values()
        self.assertEqual((listed["title"], listed["kind"]), ("Visit letter", "letter"))
        self.assertEqual([d["kind"] for d in documents.listing(db, pid)["docs"]], ["letter"])
        events = [e for e in json.loads(records.served(db, pid))["events"] if isinstance(e.get("doc"), dict)]
        self.assertEqual([e["doc"] for e in events], [{"kind": "letter", "tags": []}] * 2, "both records say the same")
        visit = min(events, key=lambda e: e["id"])
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(visit), {"kind": "insurance"}, None)
        (listed,) = records.document_list(db, pid)[1].values()
        self.assertEqual((listed["title"], listed["kind"]), ("Visit letter", "insurance"))
        self.assertEqual([d["kind"] for d in documents.listing(db, pid)["docs"]], ["insurance"])

    def test_the_details_order_is_built_once_a_pass(self):
        """(task review: 1,000 documents x 20,000 details took 1.85 s) annotate and listed read the details' order once
        a pass, never once a document: counted, so the test isn't a timing."""
        pid = prof.create_profile(db, "Kai (fictional)", owner_id=ROBIN.get("id"))
        events, details = [], {}
        for n in range(1000):   # an untitled visit and a titled letter holding each file, so every one needs a default
            a, b = 2 * n + 1, 2 * n + 2
            events += [{"id": a, "t": DAY + "T09:00:00", "k": "visit", "title": ""},
                       {"id": b, "t": DAY + "T09:30:00", "k": "letter", "title": f"Letter {n}"}]
            details[str(a)] = details[str(b)] = {"type": "file", "url": f"/documents/d{n}", "ext": "pdf"}
        for n in range(18000):   # 20,000 details in all
            details[str(10000 + n)] = {"type": "note", "text": "fictional"}
        data = {"events": events, "details": details}
        with mock.patch.object(documents, "details_order", wraps=documents.details_order) as counted:  # weakened: wraps the real details_order only to count its calls
            doccat.annotate(db, pid, data)
            self.assertEqual(counted.call_count, 1, "annotate builds the order once")
            got = documents.listed(data)
            self.assertEqual(counted.call_count, 2, "listed builds it once too")
        self.assertEqual(len(got), 1000)
        self.assertEqual(got["d7"], {"events": [15, 16], "title": "Letter 7", "t": DAY, "kind": "letter"})


DETAILS_ROLES = {"robin": None, "eddie": "editor", "vera": "viewer", "stan": None}   # robin owns it; stan's isn't shared
DETAILS_PW = "harbour lantern pebble crow"   # fictional


class DetailsRoute(unittest.TestCase):
    """(Task 5) PUT …/documents/{doc}/details: an editor's; Title and Date are corrections of the document's first
    record, the rest its catalogue row (doccat.clean over the row, filed), logged as a count; a gone tag, too much text
    and another profile's document refused in words."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password=DETAILS_PW)[0]
        cls.uid = {"robin": ROBIN["id"]}
        for n in ("eddie", "vera", "stan"):
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=DETAILS_PW)[0]
        cls.pid = prof.create_profile(db, "Ash (fictional)", owner_id=cls.uid["robin"])
        for n, role in DETAILS_ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        cls.time_part = "T09:15:00"
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "details-set"),
                            [{"id": 1, "t": DAY + cls.time_part, "k": "letter", "title": "Clinic letter", "key": "fhir:DocumentReference/cl-1"},
                             {"id": 2, "t": DAY + "T11:00:00", "k": "document", "title": "Insurance card", "key": "fhir:DocumentReference/ic-1"}],
                            {"clinic.pdf": b"%PDF-1.4 a fictional clinic letter", "card.pdf": b"%PDF-1.4 a fictional card"}))
        docs = {d["events"][0]: d["doc"] for d in documents.listing(db, cls.pid)["docs"]}
        cls.event_id = next(e["id"] for e in cls.events(cls.pid) if e.get("title") == "Clinic letter")
        cls.card_id = next(e["id"] for e in cls.events(cls.pid) if e.get("title") == "Insurance card")
        cls.doc_id, cls.card_doc = docs[cls.event_id], docs[cls.card_id]
        cls.url = f"/api/profiles/{cls.pid}/documents/{cls.doc_id}/details"
        with dbm.transaction(db):
            cls.tag = db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, ?, 2, 0)", (cls.pid, crypto.enc("Dental"))).lastrowid
            cls.tag_deleted = db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, ?, 4, 0)", (cls.pid, crypto.enc("Gone"))).lastrowid
            db.execute("DELETE FROM doc_tags WHERE id=?", (cls.tag_deleted,))
        cls.c = {}
        for n in DETAILS_ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": DETAILS_PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c

    def setUp(self):   # each test from no catalogue
        with dbm.transaction(db):
            db.execute("DELETE FROM doc_catalog WHERE profile_id=?", (self.pid,))
            records._bump(db, self.pid)

    @staticmethod
    def events(pid):
        return json.loads(records.served(db, pid))["events"]

    def served_id(self, eid, pid=None):
        return next(e for e in self.events(pid or self.pid) if e.get("id") == eid)

    def put(self, who, url, body):
        return (self.c[who] if who else TestClient(main.app)).put(url, json=body, headers=H)

    def logged(self, pid=None):
        return [(r["action"], json.loads(crypto.dec(r["detail"])) if r["detail"] else None)
                for r in db.execute("SELECT action, detail FROM activity WHERE profile_id=? ORDER BY id", (pid or self.pid,))]

    def test_roles(self):
        url = f"/api/profiles/{self.pid}/documents/{self.doc_id}/details"
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.put(who, url, {"note": "n"}).status_code, want, who)
        r = self.put("eddie", url, {"kind": "letter", "from": "Dr. Lin (fictional)", "note": "Crown appointment confirmed.", "kept": "Blue folder"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["doc"], self.doc_id)
        mine = next(e for e in r.json()["records"]["events"] if e["id"] == self.event_id)
        self.assertEqual(mine["doc"], {"kind": "letter", "from": "Dr. Lin (fictional)", "note": "Crown appointment confirmed.",
                                       "kept": "Blue folder", "filed": True, "tags": []})
        self.assertTrue(r.headers["x-records-rev"])

    def test_what_isnt_sent_is_kept(self):   # (lead ruling F9) a field left out is never a removal
        self.assertEqual(self.put("robin", self.url, {"from": "Dr. Lin (fictional)", "tags": [self.tag]}).status_code, 200)
        r = self.put("robin", self.url, {"note": "x"})
        self.assertEqual(r.status_code, 200, r.text)
        doc = self.served_id(self.event_id)["doc"]
        self.assertEqual((doc["from"], doc["tags"], doc["note"]), ("Dr. Lin (fictional)", [self.tag], "x"))
        r = self.put("robin", self.url, {"from": None, "note": ""})   # sent empty: removed
        self.assertEqual(r.status_code, 200, r.text)
        doc = self.served_id(self.event_id)["doc"]
        self.assertNotIn("from", doc)
        self.assertNotIn("note", doc)
        self.assertEqual(doc["tags"], [self.tag])

    def test_a_field_changed_since_is_refused_with_both_kept(self):
        """A save says what each field it changes held ("was"): one someone else changed since is refused (409), nothing
        saved, with what it holds now; sent again with that, it's saved. A field nobody else changed is saved at once."""
        self.assertEqual(self.put("robin", self.url, {"note": "Ask Dr Lee about page 2", "was": {"note": None}}).status_code, 200)
        r = self.put("eddie", self.url, {"note": "Copy sent to school", "from": "Clinic", "was": {"note": None, "from": None}})
        self.assertEqual((r.status_code, r.json()["now"]), (409, {"note": "Ask Dr Lee about page 2"}))
        doc = self.served_id(self.event_id)["doc"]
        self.assertEqual((doc["note"], doc.get("from")), ("Ask Dr Lee about page 2", None), "nothing of a refused save is kept")
        self.assertEqual(self.put("eddie", self.url, {"kept": "Safe", "was": {"kept": None}}).status_code, 200)
        r = self.put("eddie", self.url, {"note": "Copy sent to school", "was": {"note": "Ask Dr Lee about page 2"}})
        self.assertEqual((r.status_code, self.served_id(self.event_id)["doc"]["note"]), (200, "Copy sent to school"))
        # a Title and Date, compared as shown; what both changed to the same is no conflict
        try:
            self.assertEqual(self.put("robin", self.url, {"title": "Clinic letter, May", "date": "2026-10-15", "was": {"title": "Clinic letter", "date": DAY}}).status_code, 200)
            r = self.put("eddie", self.url, {"title": "Letter", "date": "2026-10-15", "was": {"title": "Clinic letter", "date": DAY}})
            self.assertEqual((r.status_code, r.json()["now"]), (409, {"title": "Clinic letter, May"}))
        finally:
            with dbm.transaction(db):
                db.execute("DELETE FROM edits WHERE profile_id=?", (self.pid,))
                records._bump(db, self.pid)
        # the Kind worked out for it, until someone picks one
        self.assertEqual(self.put("robin", self.url, {"kind": "report", "was": {"kind": "letter"}}).status_code, 200)
        r = self.put("eddie", self.url, {"kind": "other", "was": {"kind": "letter"}})
        self.assertEqual((r.status_code, r.json()["now"]), (409, {"kind": "report"}))
        self.assertEqual(self.put("eddie", self.url, {"note": "x", "was": {"note": 5}}).status_code, 422)

    def test_a_title_with_a_space_at_its_end_is_no_change(self):
        """A title imported with a space at its end, which the page sends without it, isn't someone else's change"""
        pid = prof.create_profile(db, "Kim (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "spaced"), [{"id": 1, "t": DAY + "T09:00:00", "k": "letter", "title": " Discharge letter ", "key": "fhir:DocumentReference/spaced"}],
                                             {"a.pdf": b"%PDF-1.4 spaced"}))
        url = f"/api/profiles/{pid}/documents/{documents.listing(db, pid)['docs'][0]['doc']}/details"
        for was in ("Other", "Discharge letter", " Discharge letter "):
            r = self.put("robin", url, {"title": "Discharge", "was": {"title": was}})
            if was == "Other":
                self.assertEqual((r.status_code, r.json()["now"]), (409, {"title": "Discharge letter"}))
                continue
            self.assertEqual(r.status_code, 200, r.text)
            with dbm.transaction(db):
                db.execute("DELETE FROM edits WHERE profile_id=?", (pid,))
                records._bump(db, pid)

    def test_spaces_and_line_breaks_are_never_someone_elses_change(self):
        """However a field was typed (or a title imported), what the page then holds of it can be changed by the same person,
        and what someone else did change is refused once: sent again with what it holds now, it's saved."""
        odd = {"note": ["  - from the school\n  - page 2", "\nCopy sent", "Copy  sent \r\n\r\n page 2 \n", "\ufeffCopy", "\tCopy", "\u00a0Copy\u00a0", "   ", "\n \n", "Plain"],
               "from": ["  Dr.  Lin ", "\ufeffDr. Lin", "Dr.\u00a0Lin", "   ", "Plain"], "kept": [" Blue  folder ", "\ufeffBlue folder", "\u2003Blue folder", "  ", "Plain"]}
        for k, texts in odd.items():
            for typed in texts:
                with self.subTest(field=k, typed=typed):
                    self.assertEqual(self.put("robin", self.url, {k: "First"}).status_code, 200)
                    self.assertEqual(self.put("robin", self.url, {k: typed, "was": {k: "First"}}).status_code, 200)
                    held = self.served_id(self.event_id)["doc"].get(k)
                    self.assertEqual(self.put("robin", self.url, {k: typed, "was": {k: "First"}}).status_code, 200, "the same words as it holds")
                    r = self.put("eddie", self.url, {k: "Theirs", "was": {k: "First"}})
                    self.assertEqual((r.status_code, r.json().get("now")), (409, {k: held}), "someone else's change")
                    self.assertEqual(self.put("eddie", self.url, {k: "Theirs", "was": {k: r.json()["now"][k]}}).status_code, 200, "sent again")
                    self.assertEqual(self.put("robin", self.url, {k: typed}).status_code, 200)
                    self.assertEqual(self.put("robin", self.url, {k: (held or "") + " more", "was": {k: held}}).status_code, 200, "changed by who typed it")
                    self.assertEqual(self.put("robin", self.url, {k: typed}).status_code, 200)
                    self.assertEqual(self.put("robin", self.url, {k: "  ", "was": {k: held}}).status_code, 200, "emptied with spaces")
                    self.assertNotIn(k, self.served_id(self.event_id)["doc"])
        # a note's own indentation is part of it: someone else's change of that is one
        self.assertEqual(self.put("robin", self.url, {"note": "  - page 2"}).status_code, 200)
        self.assertEqual(self.put("eddie", self.url, {"note": "Theirs", "was": {"note": "- page 2"}}).status_code, 409)

    def test_a_legal_kind_changed_as_someone_else_changed_the_kind(self):
        """The document is no key document any more: the refusal says its Kind too, so the page's Save again sends both."""
        self.assertEqual(self.put("robin", self.url, {"kind": "key", "keyKind": "poa"}).status_code, 200)
        self.assertEqual(self.put("eddie", self.url, {"kind": "letter", "was": {"kind": "key"}}).status_code, 200)
        r = self.put("robin", self.url, {"keyKind": "polst", "was": {"keyKind": "poa"}})
        self.assertEqual((r.status_code, r.json().get("now")), (409, {"keyKind": None, "kind": "letter"}))
        self.assertEqual(self.put("robin", self.url, {"kind": "key", "keyKind": "polst", "was": {"kind": "letter", "keyKind": None}}).status_code, 200)
        doc = self.served_id(self.event_id)["doc"]
        self.assertEqual((doc["kind"], doc["keyKind"]), ("key", "polst"))

    def test_a_title_however_it_was_imported_can_be_changed(self):
        titles = [" Discharge  letter", "\nDischarge letter\n", "\ufeffDischarge letter", "\x1cDischarge letter\x85", "\u00a0Discharge letter", "Discharge\nletter", "   ", "D" * 5000]
        pid = prof.create_profile(db, "Uma (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "titles"), [{"id": i, "t": DAY + "T09:00:00", "k": "letter", "title": t, "key": f"fhir:DocumentReference/t{i}"} for i, t in enumerate(titles, 1)],
                                             {f"t{i}.pdf": b"%PDF-1.4 title " + str(i).encode() for i in range(1, len(titles) + 1)}))
        docs = {d["events"][0]: d["doc"] for d in documents.listing(db, pid)["docs"]}
        self.assertEqual(len(docs), len(titles))
        js_space = "\t\n\x0b\x0c\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(map(chr, range(0x2000, 0x200b)))   # what the page's trim() takes off
        for eid, doc in docs.items():
            t = self.served_id(eid, pid)["title"]
            with self.subTest(title=t[:30]):
                url = f"/api/profiles/{pid}/documents/{doc}/details"
                self.assertEqual(self.put("robin", url, {"title": "   ", "was": {"title": t.strip(js_space) or None}}).status_code, 400, "a title of only spaces: refused in words, not as someone's change")
                r = self.put("robin", url, {"title": "Letter", "was": {"title": t.strip(js_space) or None}})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.put("robin", url, {"title": "Discharge", "was": {"title": "Another"}}).status_code, 409)

    def test_title_and_date_are_corrections(self):
        r = self.put("robin", self.url, {"title": "Letter from Dr. Lin", "date": "2026-10-26"})
        self.assertEqual(r.status_code, 200, r.text)
        acts = [x["action"] for x in json.loads(records.served(db, self.pid))["edits"]]
        self.assertEqual(sorted(acts), ["date", "rename"])
        e = self.served_id(self.event_id)
        self.assertEqual((e["title"], e["t"][:10]), ("Letter from Dr. Lin", "2026-10-26"))
        self.assertEqual(e["t"][10:], self.time_part)   # its time of day kept
        r = self.put("robin", self.url, {"date": "2026-10-27"})   # again: its time of day still kept
        self.assertEqual(self.served_id(self.event_id)["t"], "2026-10-27" + self.time_part)
        log = self.logged()
        self.assertIn(("edit", {"action": "rename", "title": "Clinic letter", "to": "Letter from Dr. Lin"}), log)
        self.assertIn(("edit", {"action": "date", "title": "Clinic letter"}), log)
        for bad in ({"title": ""}, {"title": " "}, {"date": "2026-02-30"}):
            r = self.put("robin", self.url, bad)
            self.assertEqual(r.status_code, 400, bad)
        for bad in ({"title": "x" * 301}, {"date": "26-10-2026"}, {"filed": False}, {"tags": list(range(1001))}, {"note": "x" * 4001}):
            self.assertEqual(self.put("robin", self.url, bad).status_code, 422, bad)
        r = self.put("robin", self.url, {"tags": list(range(101))})   # (fix round 1) over 50 said in doccat's words, not a 422
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "A document has at most 50 tags."))
        for e in json.loads(records.served(db, self.pid))["edits"]:   # put back for the other tests
            with dbm.transaction(db):
                edits.remove(db, self.pid, e["id"])

    def test_a_change_files_it(self):
        who = {"id": ROBIN["id"], "username": "robin"}
        added = []
        for words in ("A fictional letter filed by a note", "A fictional letter filed by Mark filed"):
            up = uploads.create(db, self.pid, ROBIN["id"])
            uploads.add_file(db, self.pid, up, "in.pdf", io.BytesIO(letter(words)))
            uploads.finish(db, self.pid, up)
            added.append(doc_add.add(db, self.pid, who, up, ["in.pdf"])["added"][0])
        self.assertIs(self.served_id(added[0]["event"])["doc"]["filed"], False)
        r = self.put("robin", f"/api/profiles/{self.pid}/documents/{added[0]['doc']}/details", {"note": "x"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.served_id(added[0]["event"])["doc"], {"kind": "other", "note": "x", "filed": True, "tags": []})
        url = f"/api/profiles/{self.pid}/documents/{added[1]['doc']}/details"
        self.assertEqual(self.put("robin", url, {"filed": False}).status_code, 422)
        self.assertIs(self.served_id(added[1]["event"])["doc"]["filed"], False)
        self.assertEqual(self.put("robin", url, {"filed": True}).status_code, 200)
        self.assertIs(self.served_id(added[1]["event"])["doc"]["filed"], True)
        r = self.put("robin", url, {})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "There's nothing to change."))

    def test_one_file_two_records_one_catalogue(self):
        pid = prof.create_profile(db, "Lee (fictional)", owner_id=ROBIN["id"])
        folder = dataset(os.path.join(TMP, "details-two-set"),
                         [{"id": 1, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": "fhir:Encounter/dv-1"},
                          {"id": 2, "t": DAY + "T09:30:00", "k": "letter", "title": "Visit letter", "key": "fhir:DocumentReference/vl-1"}],
                         {"letter.pdf": b"%PDF-1.4 a fictional visit letter"})
        with open(os.path.join(folder, "data.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["details"]["2"] = dict(data["details"]["1"])   # the same file, on both
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        prof.import_dataset(db, pid, folder)
        with dbm.transaction(db):
            tag = db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, ?, 1, 0)", (pid, crypto.enc("Teeth"))).lastrowid
        (listed,) = documents.listing(db, pid)["docs"]
        r = self.put("robin", f"/api/profiles/{pid}/documents/{listed['doc']}/details", {"tags": [tag]})
        self.assertEqual(r.status_code, 200, r.text)
        rows = db.execute("SELECT key_hash FROM doc_catalog WHERE profile_id=?", (pid,)).fetchall()
        visit = next(e for e in self.events(pid) if e.get("title") == "Dental visit")
        letter_ = next(e for e in self.events(pid) if e.get("title") == "Visit letter")
        self.assertLess(visit["id"], letter_["id"])
        self.assertEqual([x["key_hash"] for x in rows], [doccat.key_hash(db, edits.key_of(visit))], "one row, the first record's")
        self.assertEqual((visit["doc"]["tags"], letter_["doc"]["tags"]), ([tag], [tag]))

    def shared_file(self, name):
        """A profile of a visit (the first record) and a letter holding one file; its pid and the two as served."""
        pid = prof.create_profile(db, "Lee (fictional)", owner_id=ROBIN["id"])
        folder = dataset(os.path.join(TMP, name),
                         [{"id": 1, "t": DAY + "T09:00:00", "k": "visit", "title": "Dental visit", "key": f"fhir:Encounter/{name}-v"},
                          {"id": 2, "t": DAY + "T09:30:00", "k": "letter", "title": "Visit letter", "key": f"fhir:DocumentReference/{name}-l"}],
                         {"letter.pdf": b"%PDF-1.4 a fictional visit letter " + name.encode()})
        with open(os.path.join(folder, "data.json"), encoding="utf-8") as f:
            data = json.load(f)
        data["details"]["2"] = dict(data["details"]["1"])   # the same file, on both
        with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        prof.import_dataset(db, pid, folder)
        visit = next(e for e in self.events(pid) if e.get("title") == "Dental visit")
        letter_ = next(e for e in self.events(pid) if e.get("title") == "Visit letter")
        self.assertLess(visit["id"], letter_["id"])
        return pid, visit, letter_

    def test_hiding_or_merging_a_record_keeps_the_catalogue(self):
        """A document two records hold keeps its catalogue, its key mark and its links while its first record is hidden, or
        merged into the other: what's said of it meanwhile is in the same one row, there still once it's undone."""
        for action in ("hide", "merge"):
            with self.subTest(action=action):
                pid, visit, letter_ = self.shared_file(f"kept-{action}")
                doc = documents.listing(db, pid)["docs"][0]["doc"]
                url = f"/api/profiles/{pid}/documents/{doc}"
                self.assertEqual(self.put("robin", f"{url}/details", {"kind": "key", "keyKind": "advance_directive", "note": "First", "kept": "Blue folder"}).status_code, 200)
                self.c["robin"].post(f"/api/profiles/{pid}/followups", json={"text": "Ask about it"}, headers=H)
                fid = db.execute("SELECT id FROM followups WHERE profile_id=?", (pid,)).fetchone()["id"]
                self.assertEqual(self.c["robin"].post(f"{url}/links", json={"rec": {"type": "followup", "id": fid}}, headers=H).status_code, 201)
                with dbm.transaction(db):
                    eid, _ = edits.add(db, pid, ROBIN["id"], action, visit["id"] if action == "hide" else letter_["id"],
                                       **({} if action == "hide" else {"other_id": visit["id"]}))
                shown = lambda: next(e for e in self.events(pid) if e["id"] == letter_["id"])   # noqa: E731
                linked = lambda: any(x["type"] == "followup" for x in documents.listing(db, pid)["docs"][0]["links"])   # noqa: E731
                self.assertNotIn(visit["id"], [e["id"] for e in self.events(pid)])
                self.assertEqual((shown()["doc"]["note"], shown()["keyDoc"]), ("First", {"kind": "advance_directive", "kept": "Blue folder"}))
                self.assertTrue(linked())
                self.assertEqual(self.put("robin", f"{url}/details", {"note": "Meanwhile"}).status_code, 200)
                self.assertEqual(self.c["robin"].post(f"/api/profiles/{pid}/documents/bulk", json={"docs": [doc], "from": "Dr. Lin"}, headers=H).status_code, 200)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_catalog WHERE profile_id=?", (pid,)).fetchone()[0], 1)
                with dbm.transaction(db):
                    edits.remove(db, pid, eid)
                self.assertEqual({k: shown()["doc"][k] for k in ("kind", "note", "from")}, {"kind": "key", "note": "Meanwhile", "from": "Dr. Lin"})
                self.assertTrue(linked())

    def test_described_under_the_record_shown_while_the_first_was_hidden(self):
        """Details, a key mark or a link an earlier version kept under the record still shown, its document's first record
        hidden: they still show, and what's said of the document next is in that same row"""
        for what in ("row", "link"):
            with self.subTest(what):
                pid, visit, letter_ = self.shared_file(f"under-{what}")
                doc = documents.listing(db, pid)["docs"][0]["doc"]
                url = f"/api/profiles/{pid}/documents/{doc}"
                if what == "row":
                    with dbm.transaction(db):
                        doccat.put(db, pid, edits.key_of(letter_), {"kind": "key", "keyKind": "advance_directive", "kept": "Blue folder", "note": "Signed copy", "filed": True}, None)
                else:
                    self.c["robin"].post(f"/api/profiles/{pid}/followups", json={"text": "Ask about it"}, headers=H)
                    fid = db.execute("SELECT id FROM followups WHERE profile_id=?", (pid,)).fetchone()["id"]
                    self.assertEqual(self.c["robin"].post(f"{url}/links", json={"rec": {"type": "followup", "id": fid}}, headers=H).status_code, 201)
                    with dbm.transaction(db):
                        db.execute("UPDATE doc_links SET doc_hash=? WHERE profile_id=?", (doccat.key_hash(db, edits.key_of(letter_)), pid))
                with dbm.transaction(db):
                    edits.add(db, pid, ROBIN["id"], "hide", visit["id"])
                    records._bump(db, pid)
                shown = lambda: next(e for e in self.events(pid) if e["id"] == letter_["id"])   # noqa: E731
                if what == "link":
                    self.assertTrue(any(x["type"] == "followup" for x in documents.listing(db, pid)["docs"][0]["links"]))
                    continue
                self.assertEqual((shown()["doc"]["note"], shown().get("keyDoc")), ("Signed copy", {"kind": "advance_directive", "kept": "Blue folder"}))
                self.assertEqual(self.put("robin", f"{url}/details", {"note": "Meanwhile"}).status_code, 200)
                self.assertEqual((shown()["doc"]["note"], shown()["doc"]["kind"]), ("Meanwhile", "key"))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_catalog WHERE profile_id=?", (pid,)).fetchone()[0], 1)

    def test_a_key_mark_is_the_documents(self):   # (final review, Important 1) the ⋯ mark and Details' Kind one row
        pid, visit, letter_ = self.shared_file("key-shared")
        both = lambda: [self.served_id(e["id"], pid) for e in (visit, letter_)]
        url = f"/api/profiles/{pid}/keydocs"
        r = self.c["robin"].put(url, json={"event": letter_["id"], "kind": "dnr", "kept": "fridge door"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        rows = db.execute("SELECT key_hash FROM doc_catalog WHERE profile_id=?", (pid,)).fetchall()
        self.assertEqual([x["key_hash"] for x in rows], [doccat.key_hash(db, edits.key_of(visit))], "the first record's row")
        for e in both():
            self.assertEqual(e["doc"]["kind"], "key", e["title"])
            self.assertEqual(e["keyDoc"], {"kind": "dnr", "kept": "fridge door"}, e["title"])
        self.assertEqual([x["line"] for x in keydocs.on_card(json.loads(records.served(db, pid)))], ["DNR order: on file (kept at fridge door)"])
        (listed,) = documents.listing(db, pid)["docs"]
        r = self.put("robin", f"/api/profiles/{pid}/documents/{listed['doc']}/details", {"kind": "letter"})
        self.assertEqual(r.status_code, 200, r.text)
        for e in both():
            self.assertEqual(e["doc"]["kind"], "letter", e["title"])
            self.assertNotIn("keyDoc", e, e["title"])
        self.assertEqual(keydocs.on_card(json.loads(records.served(db, pid))), [])
        # Details' Kind = Key (with its legal kind) is the mark the letter's ⋯ unmarks
        r = self.put("robin", f"/api/profiles/{pid}/documents/{listed['doc']}/details", {"kind": "key", "keyKind": "poa"})
        self.assertEqual(r.status_code, 200, r.text)
        for e in both():
            self.assertEqual(e["keyDoc"], {"kind": "poa", "kept": "fridge door"}, e["title"])
        r = self.c["robin"].delete(f"{url}/{letter_['id']}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        for e in both():
            self.assertNotIn("keyDoc", e, e["title"])
            self.assertNotEqual(e["doc"]["kind"], "key", e["title"])
        self.assertEqual(self.c["robin"].delete(f"{url}/{letter_['id']}", headers=H).status_code, 404, "no mark left to take")

    def test_a_marks_move_from_a_second_record_lands_on_the_first(self):   # (final review, Important 1)
        pid, visit, letter_ = self.shared_file("key-moved")
        with dbm.transaction(db):
            old_marks(db, pid, {edits.key_of(letter_): {"kind": "organ", "kept": "wallet"}})
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 1)
        self.assertIsNone(doccat.row(db, pid, edits.key_of(letter_)))
        self.assertEqual(doccat.row(db, pid, edits.key_of(visit))["body"], {"kind": "key", "keyKind": "organ", "kept": "wallet", "filed": True})
        for e in (visit, letter_):
            self.assertEqual(self.served_id(e["id"], pid)["keyDoc"], {"kind": "organ", "kept": "wallet"}, e["title"])

    def test_a_later_records_mark_merges_into_the_first_records_row(self):   # (coordinator ruling) a mark is never lost
        """The first record holds an Add's Inbox row (Kind Other, not filed) and dev's keyDocs marks a later record holding
        the same file: the row becomes the key document (its legal kind and Kept at the mark's, filed), its From, tags and
        note kept, and the card says it."""
        pid, visit, letter_ = self.shared_file("key-merged")
        with dbm.transaction(db):
            tag = db.execute("INSERT INTO doc_tags(profile_id, name, colour, created) VALUES(?, ?, 1, 0)", (pid, crypto.enc("Legal"))).lastrowid
            doccat.put(db, pid, edits.key_of(visit), {"kind": "other", "from": "Dr. Lin (fictional)", "tags": [tag], "note": "Signed copy.",
                                                      "kept": "shelf", "filed": False}, None)
            old_marks(db, pid, {edits.key_of(letter_): {"kind": "dnr", "kept": "fridge door"}})
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 1)
        self.assertEqual(doccat.row(db, pid, edits.key_of(visit))["body"],
                         {"kind": "key", "keyKind": "dnr", "from": "Dr. Lin (fictional)", "tags": [tag], "note": "Signed copy.",
                          "kept": "fridge door", "filed": True})
        self.assertIsNone(doccat.row(db, pid, edits.key_of(letter_)))
        self.assertEqual(settings.stored(db, "profile", pid)["keyDocs"], {})
        for e in (visit, letter_):
            self.assertEqual(self.served_id(e["id"], pid)["keyDoc"], {"kind": "dnr", "kept": "fridge door"}, e["title"])
        self.assertEqual([x["line"] for x in keydocs.on_card(json.loads(records.served(db, pid)))], ["DNR order: on file (kept at fridge door)"])

    def test_two_marks_of_one_file_keep_the_second_in_a_note(self):   # (#1398) a document has one legal kind
        pid, visit, letter_ = self.shared_file("key-two")
        with dbm.transaction(db):
            old_marks(db, pid, {edits.key_of(visit): {"kind": "poa", "kept": "safe"}, edits.key_of(letter_): {"kind": "dnr", "kept": "fridge door"}})
        dbm.meta_set(db, doccat.MOVE, "1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(doccat.move_keydocs(db), 1)
        self.assertEqual(doccat.row(db, pid, edits.key_of(visit))["body"],
                         {"kind": "key", "keyKind": "poa", "kept": "safe", "filed": True,
                          "note": "Also marked as DNR order (kept at fridge door) before this version."})
        self.assertIn(f"Profile {pid}: 1 key document mark(s) put in a note", out.getvalue())
        self.assertNotIn("fridge", out.getvalue(), "the log holds no words of the records")
        self.assertEqual([x["line"] for x in keydocs.on_card(json.loads(records.served(db, pid)))], ["Healthcare power of attorney: on file (kept at safe)"])
        before = doccat.row(db, pid, edits.key_of(visit))["body"]
        dbm.meta_set(db, doccat.MOVE, "1")   # a second start
        self.assertEqual(doccat.move_keydocs(db), 0)
        self.assertEqual(doccat.row(db, pid, edits.key_of(visit))["body"], before, "nothing added twice")

    def test_a_mark_with_no_place_and_no_room_for_its_note(self):   # (#1398)
        body, put_in, left = doccat._also_marked({"kind": "key", "note": "Mine."}, [{"kind": "organ", "kept": ""}])
        self.assertEqual((body["note"], put_in, left), ("Mine.\nAlso marked as Organ donation before this version.", 1, 0))
        same, put_in, left = doccat._also_marked(body, [{"kind": "organ", "kept": ""}])
        self.assertEqual((same, put_in, left), (body, 0, 0), "a line already there isn't added again")
        mine = "x" * (doccat.NOTE_MOST - 5)
        full, put_in, left = doccat._also_marked({"kind": "key", "note": mine}, [{"kind": "dnr", "kept": "fridge"}])
        self.assertEqual((full["note"], put_in, left), (mine, 0, 1), "the person's own words are never cut")

    def test_an_imports_later_mark_changes_no_row_here(self):   # (final review) only the start-up move merges
        """An import's keyDocs (an older export's settings, an old page) marking a later record holding the file never
        changes the first record's row already here: an import adds rows, it never changes one (docs/security-review.md)."""
        pid, visit, letter_ = self.shared_file("key-import")
        mine = {"kind": "letter", "from": "Dr. Lin (fictional)", "filed": True}
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(visit), mine, None)
            settings.put(db, "keyDocs", {edits.key_of(letter_): {"kind": "dnr", "kept": "drawer"}}, "profile", pid)
        self.assertEqual(doccat.row(db, pid, edits.key_of(visit))["body"], mine)
        self.assertIsNone(doccat.row(db, pid, edits.key_of(letter_)))
        self.assertEqual(settings.stored(db, "profile", pid)["keyDocs"], {})

    def test_a_later_records_mark_leaves_the_first_records_own_mark(self):   # (coordinator ruling) the first's own wins
        pid, visit, letter_ = self.shared_file("key-kept")
        own = {"kind": "key", "keyKind": "poa", "kept": "safe", "filed": True}
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(visit), own, None)
            old_marks(db, pid, {edits.key_of(letter_): {"kind": "dnr", "kept": "fridge door"}})
        dbm.meta_set(db, doccat.MOVE, "1")
        self.assertEqual(doccat.move_keydocs(db), 0)
        self.assertEqual(doccat.row(db, pid, edits.key_of(visit))["body"], own)
        self.assertIsNone(doccat.row(db, pid, edits.key_of(letter_)))
        self.assertEqual(settings.stored(db, "profile", pid)["keyDocs"], {})
        for e in (visit, letter_):
            self.assertEqual(self.served_id(e["id"], pid)["keyDoc"], {"kind": "poa", "kept": "safe"}, e["title"])

    def test_a_gone_tag_is_refused(self):
        r = self.put("robin", self.url, {"tags": [self.tag_deleted]})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "That tag isn't one of this profile's."))
        self.assertIsNone(db.execute("SELECT id FROM doc_tags WHERE id=?", (self.tag_deleted,)).fetchone(), "never made again")

    def test_text_is_cleaned_and_capped(self):
        r = self.put("robin", self.url, {"from": "<script>x</script>‮", "kept": "shelf\r\n two"})
        self.assertEqual(r.status_code, 200, r.text)
        doc = self.served_id(self.event_id)["doc"]
        self.assertEqual((doc["from"], doc["kept"]), ("<script>x</script>", "shelf two"))
        for body, said in (({"note": "x" * 2001}, "A note is at most 2,000 characters."),
                           ({"from": "x" * 201}, "From is at most 200 characters."),
                           ({"kept": "x" * 201}, "Kept at is at most 200 characters."),
                           ({"kind": "memo"}, "A document's Kind is one of the list."),
                           ({"kind": "key"}, doccat.KEY_KIND_WORDS)):
            r = self.put("robin", self.url, body)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, said))
        self.assertEqual(self.served_id(self.event_id)["doc"]["from"], "<script>x</script>", "a refusal writes nothing")

    def test_logged_as_a_count(self):
        before = len(self.logged())
        r = self.put("robin", self.url, {"from": "Dr. Quill (fictional)", "note": "Wisdom tooth note.", "kept": "Green box"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.logged()[before:], [("documents", {"change": "details", "count": 1})])
        every = " ".join(crypto.dec(x["detail"]) or "" for x in db.execute("SELECT detail FROM activity WHERE detail IS NOT NULL"))
        for words in ("Dr. Quill", "Wisdom tooth", "Green box"):
            self.assertNotIn(words, every)

    def test_another_profiles_document_is_404(self):
        theirs = prof.create_profile(db, "Stan's (fictional)", owner_id=self.uid["stan"])
        prof.import_dataset(db, theirs, dataset(os.path.join(TMP, "details-theirs"),
                            [{"id": 1, "t": DAY + "T08:00:00", "k": "letter", "title": "Their letter", "key": "fhir:DocumentReference/th-1"}],
                            {"theirs.pdf": b"%PDF-1.4 a fictional letter of another profile"}))
        (doc,) = [d["doc"] for d in documents.listing(db, theirs)["docs"]]
        for d in (doc, "no-such-document"):
            r = self.put("robin", f"/api/profiles/{self.pid}/documents/{d}/details", {"note": "n"})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "There's no such document in this profile's records."))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_catalog WHERE profile_id=?", (theirs,)).fetchone()[0], 0)

    def test_a_key_document_counts_toward_the_cap(self):   # move_profile's cap, on every way a document becomes one
        pid = prof.create_profile(db, "Cap (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, pid, dataset(os.path.join(TMP, "details-cap"),
                            [{"id": 1, "t": DAY + "T08:00:00", "k": "document", "title": "One more directive", "key": "fhir:DocumentReference/cap-1"},
                             {"id": 2, "t": DAY + "T08:30:00", "k": "document", "title": "Kept one", "key": "fhir:DocumentReference/cap-2"}],
                            {"more.pdf": b"%PDF-1.4 a fictional directive", "kept.pdf": b"%PDF-1.4 a fictional kept one"}))
        kept = next(e for e in self.events(pid) if e.get("title") == "Kept one")
        more = next(e for e in self.events(pid) if e.get("title") == "One more directive")
        with dbm.transaction(db):
            for n in range(keydocs.MOST - 1):   # marks of records gone since: still key documents
                doccat.put(db, pid, f"fhir:DocumentReference/gone-{n}", {"kind": "key", "keyKind": "other", "filed": True}, None)
            doccat.put(db, pid, edits.key_of(kept), {"kind": "key", "keyKind": "poa", "filed": True}, None)
        docs = {d["events"][0]: d["doc"] for d in documents.listing(db, pid)["docs"]}
        r = self.put("robin", f"/api/profiles/{pid}/documents/{docs[more['id']]}/details", {"kind": "key", "keyKind": "dnr"})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "At most 100 key documents."))
        r = self.c["robin"].put(f"/api/profiles/{pid}/keydocs", json={"event": more["id"], "kind": "dnr", "kept": ""}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "At most 100 key documents."))
        self.assertNotIn("keyDoc", next(e for e in self.events(pid) if e["id"] == more["id"]))
        r = self.c["robin"].put(f"/api/profiles/{pid}/keydocs", json={"event": kept["id"], "kind": "poa", "kept": "safe"}, headers=H)
        self.assertEqual(r.status_code, 200, "one that's a key document already may change")
        r = self.put("robin", f"/api/profiles/{pid}/documents/{docs[kept['id']]}/details", {"note": "Signed copy."})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.put("robin", f"/api/profiles/{pid}/documents/{docs[more['id']]}/details", {"kind": "letter"}).status_code, 200)

    def test_an_empty_key_is_said_in_words(self):
        for key in ("", "   ", None):
            with self.assertRaises(doccat.CatalogError):
                doccat.key_hash(db, key)



class Tags(unittest.TestCase):
    """(Task 6) a profile's document tags: made, renamed, recoloured, deleted (taken off every document, its filed state
    kept) and restored with Undo; names checked in words (lead ruling F19), sealed at rest; an editor's to change, a
    viewer's to read."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password=DETAILS_PW)[0]
        cls.uid = {"robin": ROBIN["id"]}
        for n in ("eddie", "vera", "stan"):
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=DETAILS_PW)[0]
        cls.pid = prof.create_profile(db, "Tam (fictional)", owner_id=cls.uid["robin"])
        for n, role in DETAILS_ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "tags-set"),
                            [{"id": n, "t": DAY + f"T0{n}:00:00", "k": "letter", "title": f"Tag letter {n}", "key": f"fhir:DocumentReference/tg-{n}"}
                             for n in (1, 2, 3, 4)],
                            {f"tag{n}.pdf": f"%PDF-1.4 a fictional tagged letter {n}".encode() for n in (1, 2, 3, 4)}))
        cls.theirs = prof.create_profile(db, "Stan's tags (fictional)", owner_id=cls.uid["stan"])
        cls.c = {}
        for n in DETAILS_ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": DETAILS_PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c

    def setUp(self):   # each test from no tags and no catalogue
        with dbm.transaction(db):
            for t in ("doc_tags", "doc_catalog"):
                db.execute(f"DELETE FROM {t} WHERE profile_id IN (?, ?)", (self.pid, self.theirs))
            records._bump(db, self.pid)

    def call(self, who, method, path, body=None, pid=None):
        c = self.c[who] if who else TestClient(main.app)
        return c.request(method, f"/api/profiles/{pid or self.pid}{path}", json=body, headers=H)

    def post(self, who, path, body, pid=None):
        return self.call(who, "POST", path, body, pid)

    def put(self, who, path, body, pid=None):
        return self.call(who, "PUT", path, body, pid)

    def events(self):
        return {e["title"]: e for e in json.loads(records.served(db, self.pid))["events"] if e.get("title", "").startswith("Tag letter")}

    def tag_rows(self, *tagged, tid, filed=(True, True, True)):
        """Catalogue rows for the letters named, each holding tid among others; filed as given."""
        ev = self.events()
        with dbm.transaction(db):
            for name, f in zip(tagged, filed):
                doccat.put(db, self.pid, edits.key_of(ev[name]), {"kind": "letter", "tags": [tid, 999999], "filed": f}, None)

    def test_make_rename_recolour(self):
        t = self.post("robin", "/doc-tags", {"name": "  Dental ", "colour": 3})
        self.assertEqual((t.status_code, t.json()["tag"]["name"]), (201, "Dental"), t.text)
        tid = t.json()["tag"]["id"]
        self.assertEqual(t.json()["records"]["docTags"], [{"id": tid, "name": "Dental", "colour": 3}])
        dup = self.post("eddie", "/doc-tags", {"name": "dental", "colour": 1})
        self.assertEqual((dup.status_code, dup.json()["detail"]), (400, "There's a tag named dental already."))
        for body, said in (({"name": "", "colour": 1}, "A tag's name is 1 to 60 characters."),
                           ({"name": "   ", "colour": 1}, "A tag's name is 1 to 60 characters."),
                           ({"name": "x" * 61, "colour": 1}, "A tag's name is 1 to 60 characters."),
                           ({"name": "Ok", "colour": 12}, "A tag's colour is one of the 12."),
                           ({"name": "Ok", "colour": -1}, "A tag's colour is one of the 12.")):
            r = self.post("robin", "/doc-tags", body)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, said), body)
        self.assertEqual(self.post("robin", "/doc-tags", {"name": "x" * 60, "colour": 11}).status_code, 201, "60 is allowed")
        r = self.put("robin", f"/doc-tags/{tid}", {"name": "Teeth", "colour": 4})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["records"]["docTags"][0], {"id": tid, "name": "Teeth", "colour": 4})
        r = self.put("robin", f"/doc-tags/{tid}", {"name": "TEETH"})   # its own name in other letters: its own
        self.assertEqual(r.status_code, 200, r.text)
        r = self.put("robin", f"/doc-tags/{tid}", {"colour": 7})   # what isn't sent is kept
        self.assertEqual(r.json()["records"]["docTags"][0], {"id": tid, "name": "TEETH", "colour": 7})
        r = self.put("robin", f"/doc-tags/{tid}", {"name": "x" * 60})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, f"There's a tag named {'x' * 60} already."))
        r = self.put("robin", f"/doc-tags/{tid}", {})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "There's nothing to change."))
        self.assertEqual(self.put("robin", f"/doc-tags/{tid}", {"name": "<b>‮Bad\r\nname</b>"}).json()["records"]["docTags"][0]["name"],
                         "<b>Bad name</b>", "folded, format characters removed, shown as text by the page")
        got = self.call("vera", "GET", "/doc-tags")
        self.assertEqual(got.status_code, 200, got.text)
        self.assertEqual([t["name"] for t in got.json()["tags"]], ["<b>Bad name</b>", "x" * 60])

    def test_get_counts_the_documents(self):   # (lead ruling F10) the Profile page's card asks with the count
        tid = self.post("robin", "/doc-tags", {"name": "Insurance", "colour": 2}).json()["tag"]["id"]
        self.tag_rows("Tag letter 1", "Tag letter 2", tid=tid)
        self.assertEqual(self.call("robin", "GET", "/doc-tags").json(), {"tags": [{"id": tid, "name": "Insurance", "colour": 2, "count": 2}]})

    def test_delete_takes_it_off_every_document_and_undo_puts_it_back(self):
        tid = self.post("robin", "/doc-tags", {"name": "Insurance", "colour": 2}).json()["tag"]["id"]
        other = self.post("robin", "/doc-tags", {"name": "Billing", "colour": 5}).json()["tag"]["id"]
        ev = self.events()
        with dbm.transaction(db):
            for name, filed in (("Tag letter 1", True), ("Tag letter 2", False), ("Tag letter 3", True)):
                doccat.put(db, self.pid, edits.key_of(ev[name]), {"kind": "letter", "tags": [other, tid], "filed": filed}, None)
            doccat.put(db, self.pid, edits.key_of(ev["Tag letter 4"]), {"kind": "letter", "tags": [other], "filed": True}, None)
        before = {r["id"]: r["changed"] for r in db.execute("SELECT id, changed FROM doc_catalog WHERE profile_id=?", (self.pid,))}
        r = self.call("eddie", "DELETE", f"/doc-tags/{tid}")
        self.assertEqual(r.status_code, 200, r.text)
        undo = r.json()["undo"]
        self.assertEqual((undo["id"], undo["name"], undo["colour"], len(undo["docs"])), (tid, "Insurance", 2, 3))
        self.assertEqual(r.json()["records"]["docTags"], [{"id": other, "name": "Billing", "colour": 5}])
        ev = self.events()
        for n in (1, 2, 3, 4):
            self.assertEqual(ev[f"Tag letter {n}"]["doc"]["tags"], [other], n)
        self.assertIs(ev["Tag letter 2"]["doc"]["filed"], False, "untagging is not filing (lead ruling F19)")
        self.assertIsNone(db.execute("SELECT id FROM doc_tags WHERE id=?", (tid,)).fetchone())
        self.assertFalse(any(tid in b.get("tags", []) for b in doccat.rows(db, self.pid).values()), "off every body, not only hidden")
        self.assertEqual(self.call("robin", "DELETE", f"/doc-tags/{tid}").status_code, 404, "deleted once")
        r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": {**undo, "id": other}})
        self.assertEqual(r.status_code, 400, "the URL's tag is the undo's (lead ruling F19)")
        r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": undo})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["tag"], {"id": tid, "name": "Insurance", "colour": 2})
        ev = self.events()
        for n in (1, 2, 3):
            self.assertEqual(ev[f"Tag letter {n}"]["doc"]["tags"], [other, tid], n)
        self.assertEqual(ev["Tag letter 4"]["doc"]["tags"], [other])
        self.assertIs(ev["Tag letter 2"]["doc"]["filed"], False, "nor is putting it back")
        self.assertEqual(r.json()["records"]["docTags"], [{"id": other, "name": "Billing", "colour": 5}, {"id": tid, "name": "Insurance", "colour": 2}])
        again = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": undo})
        self.assertEqual((again.status_code, again.json()["detail"]), (409, "A tag named Insurance was made since, so this one can't come back."))
        self.assertEqual(set(before), {r["id"] for r in db.execute("SELECT id FROM doc_catalog WHERE profile_id=?", (self.pid,))}, "no row made or lost")
        log = [json.loads(crypto.dec(x["detail"])) for x in db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='documents' ORDER BY id", (self.pid,))]
        self.assertEqual(log[-4:], [{"change": "tag", "count": 1}] * 4, "made twice, deleted, restored")
        every = " ".join(crypto.dec(x["detail"]) or "" for x in db.execute("SELECT detail FROM activity WHERE detail IS NOT NULL"))
        self.assertNotIn("Insurance", every)

    def test_restore_skips_a_gone_row_and_another_profiles(self):
        tid = self.post("robin", "/doc-tags", {"name": "Dental", "colour": 1}).json()["tag"]["id"]
        self.tag_rows("Tag letter 1", "Tag letter 2", tid=tid)
        undo = self.call("robin", "DELETE", f"/doc-tags/{tid}").json()["undo"]
        with dbm.transaction(db):
            gone = undo["docs"][0]
            db.execute("DELETE FROM doc_catalog WHERE id=?", (gone,))
            theirs = db.execute("INSERT INTO doc_catalog(profile_id, key_hash, key, body, created) VALUES(?, 'th', ?, ?, 0)",
                                (self.theirs, crypto.enc("k"), records._enc({"kind": "letter"}))).lastrowid
        r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": {**undo, "docs": undo["docs"] + [theirs, 123456789]}})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(json.loads(crypto.dec(db.execute("SELECT body FROM doc_catalog WHERE id=?", (theirs,)).fetchone()["body"])),
                         {"kind": "letter"}, "another profile's row is never touched")
        self.assertEqual(sum(tid in b.get("tags", []) for b in doccat.rows(db, self.pid).values()), 1)

    def test_restore_after_the_name_was_taken(self):
        tid = self.post("robin", "/doc-tags", {"name": "Insurance", "colour": 2}).json()["tag"]["id"]
        self.tag_rows("Tag letter 1", tid=tid)
        undo = self.call("robin", "DELETE", f"/doc-tags/{tid}").json()["undo"]
        made = self.post("robin", "/doc-tags", {"name": "insurance", "colour": 6}).json()["tag"]
        before = (doccat.tags(db, self.pid), doccat.rows(db, self.pid))
        r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": undo})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "A tag named insurance was made since, so this one can't come back."))
        self.assertEqual((doccat.tags(db, self.pid), doccat.rows(db, self.pid)), before, "nothing changed")
        self.assertEqual(doccat.tags(db, self.pid), [made])

    def test_a_forged_undo_is_refused(self):   # (#1880) untrusted input: delete's undo altered, or made up, by an editor
        tid = self.post("robin", "/doc-tags", {"name": "Dental", "colour": 1}).json()["tag"]["id"]
        self.tag_rows("Tag letter 1", tid=tid)
        ev = self.events()
        with dbm.transaction(db):   # a row of the profile that never held the tag
            doccat.put(db, self.pid, edits.key_of(ev["Tag letter 2"]), {"kind": "letter", "filed": True}, None)
        undo = self.call("robin", "DELETE", f"/doc-tags/{tid}").json()["undo"]
        self.assertIsInstance(undo.get("sig"), str, "delete's undo is signed")
        (held,) = undo["docs"]
        never = next(i for i, _ in doccat._bodies(db, self.pid) if i != held)
        sig = undo["sig"]
        before = (doccat.tags(db, self.pid), doccat.rows(db, self.pid))
        said = "That Undo isn't the one this tag's deletion gave, so nothing was changed."
        for why, forged in (("another row", {**undo, "docs": [never]}), ("a row added", {**undo, "docs": [held, never]}),
                            ("a changed name", {**undo, "name": "Squat"}), ("a changed colour", {**undo, "colour": 7}),
                            ("no signature", {k: v for k, v in undo.items() if k != "sig"}),
                            ("a changed signature", {**undo, "sig": sig[:-1] + ("A" if sig[-1] != "A" else "B")}),
                            ("a made-up signature", {**undo, "sig": "x.y"}), ("an empty one", {**undo, "sig": ""})):
            r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": forged})
            self.assertEqual((r.status_code, r.json()["detail"]), (400, said), why)
            self.assertEqual((doccat.tags(db, self.pid), doccat.rows(db, self.pid)), before, f"nothing changed: {why}")
        r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": undo})
        self.assertEqual(r.status_code, 201, "the genuine undo still works after")
        bodies = dict(doccat._bodies(db, self.pid))
        self.assertIn(tid, bodies[held]["tags"])
        self.assertNotIn(tid, bodies[never].get("tags", []), "never put on a row that didn't hold it")

    def test_an_undo_from_another_profile_is_refused(self):   # (#1880) a token is bound to the profile that gave it
        sid = self.post("stan", "/doc-tags", {"name": "Stan's own", "colour": 9}, pid=self.theirs).json()["tag"]["id"]
        undo = self.call("stan", "DELETE", f"/doc-tags/{sid}", pid=self.theirs).json()["undo"]
        r = self.post("robin", f"/doc-tags/{sid}/restore", {"undo": undo})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "That Undo isn't the one this tag's deletion gave, so nothing was changed."))
        self.assertEqual(doccat.tags(db, self.pid), [], "not made in the other profile")
        self.assertEqual(doccat.tags(db, self.theirs), [], "nor in its own")
        r = self.post("stan", f"/doc-tags/{sid}/restore", {"undo": undo}, pid=self.theirs)
        self.assertEqual(r.status_code, 201, "in its own profile it still works")

    def test_the_name_is_sealed(self):
        name = "Orthodontics quokka (fictional)"
        self.assertEqual(self.post("robin", "/doc-tags", {"name": name, "colour": 0}).status_code, 201)
        (stored,) = db.execute("SELECT name FROM doc_tags WHERE profile_id=?", (self.pid,)).fetchall()
        self.assertTrue(stored["name"].startswith(crypto.FIELD))
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        for path in (config.DB_PATH, config.DB_PATH + "-wal"):
            if os.path.exists(path):
                with open(path, "rb") as f:
                    self.assertNotIn(b"quokka", f.read(), path)

    def test_roles_and_other_profiles(self):
        tid = self.post("robin", "/doc-tags", {"name": "Dental", "colour": 1}).json()["tag"]["id"]
        undo = {"id": tid, "name": "Dental", "colour": 1, "docs": []}
        self.assertEqual(self.call("vera", "GET", "/doc-tags").status_code, 200)
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            for method, path, body in (("POST", "/doc-tags", {"name": "Mine", "colour": 1}), ("PUT", f"/doc-tags/{tid}", {"name": "Mine"}),
                                       ("DELETE", f"/doc-tags/{tid}", None), ("POST", f"/doc-tags/{tid}/restore", {"undo": undo})):
                self.assertEqual(self.call(who, method, path, body).status_code, want, (who, method, path))
        for who, want in (("stan", 404), (None, 401)):
            self.assertEqual(self.call(who, "GET", "/doc-tags").status_code, want, who)
        stans = self.post("stan", "/doc-tags", {"name": "Stan's own", "colour": 9}, pid=self.theirs)
        self.assertEqual(stans.status_code, 201, stans.text)
        sid = stans.json()["tag"]["id"]
        for method, path, body in (("PUT", f"/doc-tags/{sid}", {"name": "Taken"}), ("DELETE", f"/doc-tags/{sid}", None)):
            r = self.call("robin", method, path, body)
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "That tag isn't one of this profile's."), method)
        for name in ("Guess", "DENTAL", ""):   # a fresh name, one this profile has, and none: all as an id never handed out
            r = self.post("robin", f"/doc-tags/{sid}/restore", {"undo": {"id": sid, "name": name, "colour": 9, "docs": []}})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "That tag isn't one of this profile's."), name)   # owner OK 2026-12-22
        r = self.post("robin", f"/doc-tags/{tid}/restore", {"undo": {**undo, "name": "Guess"}})
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "A tag named Guess was made since, so this one can't come back."),
                         "an id this profile's own tag holds")
        self.assertEqual(doccat.tags(db, self.theirs), [{"id": sid, "name": "Stan's own", "colour": 9}], "left as it was")
        self.assertEqual(self.put("robin", "/doc-tags/no-such", {"name": "x"}).status_code, 422)

    def test_a_restore_never_names_an_id_never_handed_out(self):   # untrusted input: an undo made up, not delete's
        tid = self.post("robin", "/doc-tags", {"name": "Dental", "colour": 1}).json()["tag"]["id"]
        for made_up in (tid + 1000, 2 ** 63 - 1, 2 ** 70):
            r = self.post("robin", f"/doc-tags/{made_up}/restore", {"undo": {"id": made_up, "name": "Squat", "colour": 1, "docs": []}})
            self.assertEqual((r.status_code, r.json()["detail"]), (404, "That tag isn't one of this profile's."), made_up)
        for method in ("PUT", "DELETE"):
            r = self.call("robin", method, f"/doc-tags/{2 ** 70}", {"name": "x"} if method == "PUT" else None)
            self.assertEqual(r.status_code, 404, method)
        r = self.post("robin", "/doc-tags", {"name": "Next", "colour": 2})
        self.assertEqual(r.status_code, 201, "tags are still made after")
        self.assertLess(r.json()["tag"]["id"], tid + 1000)

    def test_at_most_200(self):
        with dbm.transaction(db):
            for n in range(doccat.MAX_TAGS):
                doccat.make_tag(db, self.pid, f"Tag {n}", n % 12)
        r = self.post("robin", "/doc-tags", {"name": "One more", "colour": 0})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "A profile has at most 200 tags."))
        self.assertEqual(len(doccat.tags(db, self.pid)), 200)


class BulkRoute(unittest.TestCase):
    """(Task 7) POST …/documents/bulk: several documents tagged, re-kinded, given a From or filed at once; each
    document's row changed only in what the bulk says, filed; a document gone since the page loaded counted as
    missing, never written; Key document refused (one at a time, with its legal kind); at most 500 (lead ruling F8: in
    words, 400); logged once, as a count."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password=DETAILS_PW)[0]
        cls.uid = {"robin": ROBIN["id"]}
        for n in ("eddie", "vera", "stan"):
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=DETAILS_PW)[0]
        cls.who = {"id": ROBIN["id"], "username": "robin"}
        cls.pid = prof.create_profile(db, "Bo (fictional)", owner_id=cls.uid["robin"])
        for n, role in DETAILS_ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "bulk-set"),
                            [{"id": n, "t": DAY + f"T0{n}:00:00", "k": "letter", "title": f"Bulk letter {n}", "key": f"fhir:DocumentReference/bk-{n}"}
                             for n in (1, 2, 3)],
                            {f"bulk{n}.pdf": f"%PDF-1.4 a fictional bulk letter {n}".encode() for n in (1, 2, 3)}))
        listed = documents.listing(db, cls.pid)["docs"]
        cls.three = [d["doc"] for d in sorted(listed, key=lambda d: d["events"][0])]
        cls.theirs = prof.create_profile(db, "Stan's bulk (fictional)", owner_id=cls.uid["stan"])
        cls.c = {}
        for n in DETAILS_ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": DETAILS_PW}, headers=H)
            assert r.status_code == 200, r.text
            cls.c[n] = c

    def setUp(self):   # each test from two tags of the profile's, one of stan's, and no catalogue
        with dbm.transaction(db):
            for t in ("doc_tags", "doc_catalog"):
                db.execute(f"DELETE FROM {t} WHERE profile_id IN (?, ?)", (self.pid, self.theirs))
            db.execute("DELETE FROM activity WHERE profile_id=?", (self.pid,))
            self.t1 = doccat.make_tag(db, self.pid, "Dental", 1)["id"]
            self.t2 = doccat.make_tag(db, self.pid, "Vision", 2)["id"]
            self.foreign = doccat.make_tag(db, self.theirs, "Stan's own", 3)["id"]

    def post(self, who, path, body, pid=None):
        c = self.c[who] if who else TestClient(main.app)
        return c.post(f"/api/profiles/{pid or self.pid}{path}", json=body, headers=H)

    def doc_of(self, doc, pid=None):
        """The doc the page is served for the document's first record."""
        first = min(next(d for d in documents.listing(db, pid or self.pid)["docs"] if d["doc"] == doc)["events"])
        return next(e for e in json.loads(records.served(db, pid or self.pid))["events"] if e.get("id") == first)["doc"]

    def logged(self):
        return [(r["action"], json.loads(crypto.dec(r["detail"])) if r["detail"] else None)
                for r in db.execute("SELECT action, detail FROM activity WHERE profile_id=? ORDER BY id", (self.pid,))]

    def test_tag_kind_and_file_three(self):
        r = self.post("eddie", "/documents/bulk", {"docs": self.three, "add_tags": [self.t1], "kind": "insurance", "filed": True})
        self.assertEqual((r.status_code, r.json()["changed"]), (200, 3), r.text)
        self.assertEqual(r.json()["missing"], [])
        self.assertTrue(r.headers["x-records-rev"])
        for d in self.three:
            self.assertEqual({k: self.doc_of(d)[k] for k in ("kind", "tags", "filed")}, {"kind": "insurance", "tags": [self.t1], "filed": True})
        self.post("eddie", "/documents/bulk", {"docs": self.three[:1], "remove_tags": [self.t1]})
        self.assertEqual(self.doc_of(self.three[0])["tags"], [])
        self.assertEqual(self.doc_of(self.three[1])["tags"], [self.t1], "only the documents named")

    def test_what_isnt_sent_is_kept(self):   # (lead ruling F9, as Details) a row changed only in what the bulk says
        ev = {e["title"]: e for e in json.loads(records.served(db, self.pid))["events"] if e.get("title", "").startswith("Bulk letter")}
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(ev["Bulk letter 1"]),
                       {"kind": "letter", "from": "Dr. Lin (fictional)", "note": "Kept note.", "tags": [self.t2, 999999], "filed": False}, None)
        r = self.post("robin", "/documents/bulk", {"docs": self.three[:2], "add_tags": [self.t1, self.t2]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.doc_of(self.three[0]), {"kind": "letter", "from": "Dr. Lin (fictional)", "note": "Kept note.",
                                                      "tags": [self.t2, self.t1], "filed": True})
        self.assertEqual(self.doc_of(self.three[1])["tags"], [self.t1, self.t2])
        r = self.post("robin", "/documents/bulk", {"docs": self.three[:1], "from": "  Bay   Clinic\r\n(fictional) "})
        self.assertEqual(self.doc_of(self.three[0])["from"], "Bay Clinic (fictional)")
        self.assertEqual(self.doc_of(self.three[0])["note"], "Kept note.")
        r = self.post("robin", "/documents/bulk", {"docs": self.three[:1], "filed": True})   # Mark filed alone is a change
        self.assertEqual((r.status_code, r.json()["changed"]), (200, 1), r.text)

    def test_bulk_skips_the_gone(self):   # a document whose import was undone since the page loaded
        up = uploads.create(db, self.pid, ROBIN["id"])
        uploads.add_file(db, self.pid, up, "bulk-gone.pdf", io.BytesIO(letter("A fictional letter undone before the bulk")))
        uploads.finish(db, self.pid, up)
        added = doc_add.add(db, self.pid, self.who, up, ["bulk-gone.pdf"])["added"][0]
        history.undo(db, self.pid, added["import"], self.who)
        before = {r["key_hash"]: r["body"] for r in db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,))}
        self.assertEqual(len(before), 1, "the Add's own row, kept by the undo")
        r = self.post("robin", "/documents/bulk", {"docs": [self.three[0], added["doc"], self.three[1]], "add_tags": [self.t1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["changed"], 2)
        self.assertEqual(r.json()["missing"], [added["doc"]])
        after = {r["key_hash"]: r["body"] for r in db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,))}
        self.assertEqual({h: after[h] for h in before}, before, "the gone document's row isn't written")
        self.assertEqual(len(after), 3)
        r = self.post("robin", "/documents/bulk", {"docs": [added["doc"], "no-such-document"], "add_tags": [self.t1]})
        self.assertEqual(r.json(), {**r.json(), "changed": 0, "missing": [added["doc"], "no-such-document"]})

    def test_refusals(self):
        url = "/documents/bulk"
        for body, said in (({"docs": self.three, "kind": "key"}, "Key document is set one document at a time, with its legal kind."),
                           ({"docs": self.three}, "There's nothing to change."),
                           ({"docs": self.three, "add_tags": [], "remove_tags": []}, "There's nothing to change."),
                           ({"docs": [], "filed": True}, "There's nothing to change."),
                           ({"docs": [f"d{n}" for n in range(501)], "filed": True}, "Choose at most 500 documents."),
                           ({"docs": self.three, "add_tags": [self.foreign]}, "That tag isn't one of this profile's."),
                           ({"docs": self.three, "remove_tags": [self.foreign]}, "That tag isn't one of this profile's."),
                           ({"docs": self.three, "add_tags": [2 ** 70]}, "That tag isn't one of this profile's."),
                           ({"docs": self.three, "kind": "nonsense"}, "A document's Kind is one of the list."),
                           ({"docs": self.three, "from": "x" * 201}, "From is at most 200 characters.")):
            r = self.post("robin", url, body)
            self.assertEqual((r.status_code, r.json().get("detail")), (400, said), str(body)[:80])
        self.assertEqual(self.post("robin", url, {"docs": [f"d{n}" for n in range(500)], "filed": True}).status_code, 200, "500 is allowed")
        for body in ({"docs": [f"d{n}" for n in range(1001)], "filed": True}, {"docs": self.three, "filed": False},
                     {"docs": ["x" * 65], "filed": True}, {"docs": self.three, "add_tags": [True]}):
            self.assertEqual(self.post("robin", url, body).status_code, 422, str(body)[:80])
        with dbm.transaction(db):   # 50 tags on the first; one more would be 51: refused, nothing written
            more = [doccat.make_tag(db, self.pid, f"Many {n}", n % 12)["id"] for n in range(49)]
        self.assertEqual(self.post("robin", url, {"docs": self.three, "add_tags": [self.t1, *more]}).status_code, 200)
        before = db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=? ORDER BY key_hash", (self.pid,)).fetchall()
        r = self.post("robin", url, {"docs": self.three, "add_tags": [self.t2], "kind": "letter"})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "A document has at most 50 tags."))
        self.assertEqual(db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=? ORDER BY key_hash", (self.pid,)).fetchall(),
                         before, "nothing half-written")
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.post(who, url, {"docs": self.three, "filed": True}).status_code, want, who)
        r = self.post("stan", url, {"docs": self.three, "filed": True}, pid=self.theirs)   # robin's documents under stan's profile
        self.assertEqual((r.status_code, r.json()["changed"], r.json()["missing"]), (200, 0, self.three))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM doc_catalog WHERE profile_id=?", (self.theirs,)).fetchone()[0], 0)

    def test_a_key_document_keeps_its_kind_through_a_tag(self):
        ev = next(e for e in json.loads(records.served(db, self.pid))["events"] if e.get("title") == "Bulk letter 1")
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(ev), {"kind": "key", "keyKind": "dnr", "kept": "Fridge door", "filed": True}, None)
        r = self.post("robin", "/documents/bulk", {"docs": self.three[:1], "add_tags": [self.t1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.doc_of(self.three[0]), {"kind": "key", "keyKind": "dnr", "kept": "Fridge door", "tags": [self.t1], "filed": True})

    def test_a_bulk_kind_never_demotes_a_key_document(self):   # (lead ruling, fix round 1)
        ev = next(e for e in json.loads(records.served(db, self.pid))["events"] if e.get("title") == "Bulk letter 1")
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(ev), {"kind": "key", "keyKind": "dnr", "kept": "Fridge door", "filed": False}, None)
        r = self.post("robin", "/documents/bulk", {"docs": self.three[:2], "kind": "letter"})
        self.assertEqual((r.status_code, r.json()["changed"], r.json()["missing"]), (200, 2, []), r.text)
        self.assertEqual(self.doc_of(self.three[0]), {"kind": "key", "keyKind": "dnr", "kept": "Fridge door", "tags": [], "filed": True},
                         "stays key, with its legal kind; filed as every bulk files")
        self.assertEqual(self.doc_of(self.three[1])["kind"], "letter")
        mine = next(e for e in r.json()["records"]["events"] if e["id"] == ev["id"])
        self.assertEqual(mine["keyDoc"], {"kind": "dnr", "kept": "Fridge door"}, "still on the emergency card")

    def rows(self):
        return {r["key_hash"]: json.loads(crypto.dec(r["body"])) for r in db.execute("SELECT key_hash, body FROM doc_catalog WHERE profile_id=?", (self.pid,))}

    def in_the_inbox(self):
        """The first of the three in the Inbox, with what a person and a rule left; the others with nothing set"""
        ev = next(e for e in json.loads(records.served(db, self.pid))["events"] if e.get("title") == "Bulk letter 1")
        with dbm.transaction(db):
            doccat.put(db, self.pid, edits.key_of(ev), {"kind": "other", "from": "Old (fictional)", "tags": [self.t2], "filed": False,
                                                        "ruled": {"from": [7, "Old (fictional)"]}}, None)

    def test_a_bulk_change_undone(self):
        self.in_the_inbox()
        before = self.rows()
        for change in ({"filed": True}, {"kind": "letter"}, {"from": "Dr. Lin (fictional)"}, {"from": ""}, {"add_tags": [self.t1]}, {"remove_tags": [self.t2]}):
            u = self.post("eddie", "/documents/bulk", {"docs": self.three, **change}).json()["undo"]
            self.assertNotEqual(self.rows(), before)
            db.execute("DELETE FROM activity WHERE profile_id=?", (self.pid,))
            r = self.post("eddie", "/documents/bulk", {"undo": u})
            self.assertEqual((r.status_code, r.json()["restored"], r.json()["kept"]), (200, 3, 0), change)
            self.assertEqual(self.rows(), before, "as they were, back in the Inbox, what a rule set and rows with nothing in them too")
            self.assertIs(next(e for e in r.json()["records"]["events"] if e["title"] == "Bulk letter 1")["doc"]["filed"], False)
            self.assertEqual(self.logged(), [("documents", {"change": "bulk", "count": 3, "undo": True})])

    def test_an_undo_keeps_what_changed_since(self):
        self.in_the_inbox()
        u = self.post("eddie", "/documents/bulk", {"docs": self.three, "filed": True}).json()["undo"]
        self.post("robin", "/documents/bulk", {"docs": self.three[:1], "kind": "letter"})   # chosen since: back in the Inbox a rule could replace it
        self.assertEqual([self.post("eddie", "/documents/bulk", {"undo": u}).json()[k] for k in ("restored", "kept")], [2, 1])
        self.assertEqual({k: self.doc_of(self.three[0])[k] for k in ("kind", "filed")}, {"kind": "letter", "filed": True})
        r = self.post("eddie", "/documents/bulk", {"docs": self.three[1:], "add_tags": [self.t1], "kind": "bill"})
        self.assertEqual(self.c["eddie"].delete(f"/api/profiles/{self.pid}/doc-tags/{self.t1}", headers=H).status_code, 200)
        self.assertEqual([self.post("eddie", "/documents/bulk", {"undo": r.json()["undo"]}).json()[k] for k in ("restored", "kept")], [2, 0], "a tag deleted since is no change")

    def test_an_undo_keeps_the_same_from_chosen_since(self):
        self.in_the_inbox()   # its From set by a rule
        u = self.post("eddie", "/documents/bulk", {"docs": self.three[:1], "filed": True}).json()["undo"]
        self.post("robin", "/documents/bulk", {"docs": self.three[:1], "from": "Old (fictional)"})   # now Robin's own choice
        self.assertEqual([self.post("eddie", "/documents/bulk", {"undo": u}).json()[k] for k in ("restored", "kept")], [0, 1])
        self.assertIs(self.doc_of(self.three[0])["filed"], True, "not back where a rule could replace it")

    def test_a_mark_filed_undone(self):
        self.in_the_inbox()
        before, url = self.rows(), f"/api/profiles/{self.pid}/documents/{self.three[0]}/details"
        r = self.c["eddie"].put(url, json={"filed": True}, headers=H)
        self.assertIs(self.doc_of(self.three[0])["filed"], True)
        self.assertEqual(self.post("eddie", "/documents/bulk", {"undo": r.json()["undo"]}).json()["restored"], 1)
        self.assertEqual(self.rows(), before)
        self.assertNotIn("undo", self.c["eddie"].put(url, json={"note": "x"}, headers=H).json())

    def test_only_its_own_undo(self):
        u = self.post("eddie", "/documents/bulk", {"docs": self.three, "filed": True}).json()["undo"]
        packed, mac = u.split(".")
        theirs = doccat.change_undo(db, self.theirs, [])
        self.assertIsNone(theirs)
        with dbm.transaction(db):
            foreign = packed + "." + doccat._change_mac(db, self.theirs, base64.urlsafe_b64decode(packed))   # another profile's
        before = self.rows()
        for bad in ("", ".", "x", packed, packed + ".", u[:-1] + ("0" if u[-1] != "0" else "1"), "\u00e9." + mac, "A" + packed[1:] + "." + mac if packed[0] != "A" else "B" + u[1:], foreign, None):
            r = self.post("eddie", "/documents/bulk", {"undo": bad})
            self.assertEqual((r.status_code, r.json().get("detail")), (400, "That Undo isn't the one this change gave, so nothing was changed."), bad)
        self.assertEqual(self.post("eddie", "/documents/bulk", {"undo": u, "docs": self.three}).status_code, 400)
        self.assertEqual(self.post("eddie", "/documents/bulk", {"undo": u, "kind": "bill"}).status_code, 400)
        self.assertEqual(self.post("eddie", "/documents/bulk", {"undo": "x" * 48_001}).status_code, 422)
        for who, want in (("vera", 403), ("stan", 404), (None, 401)):
            self.assertEqual(self.post(who, "/documents/bulk", {"undo": u}).status_code, want, who)
        self.assertEqual(self.post("stan", "/documents/bulk", {"undo": u}, pid=self.theirs).status_code, 400)
        self.assertEqual(self.rows(), before, "nothing written")
        self.assertEqual(self.post("eddie", "/documents/bulk", {"undo": u}).json()["restored"], 3, "the genuine one still works")

    def test_logged_once(self):
        r = self.post("robin", "/documents/bulk", {"docs": self.three, "add_tags": [self.t1], "from": "Dr. Lin (fictional)"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.logged(), [("documents", {"change": "bulk", "count": 3})])
        raw = [r["detail"] for r in db.execute("SELECT detail FROM activity WHERE profile_id=?", (self.pid,))]
        self.assertTrue(all(d.startswith(crypto.FIELD) for d in raw), "sealed")
        self.post("robin", "/documents/bulk", {"docs": ["no-such-document"], "filed": True})
        self.assertEqual(len(self.logged()), 1, "nothing changed: nothing logged")


LETTER_A, LETTER_B = b"%PDF-1.4 a fictional letter from Dr. Lin", b"%PDF-1.4 a fictional letter from Dr. Okafor"
ZIP_DAY = "2026-10-26"
HOSTILE = ("../../etc/passwd\r\n", "/etc/shadow", "..\\..\\boot.ini", "x" * 300)
HTML_PNG, HTML_CSS = b"\x89PNG a fictional scan of a rash", b"body { font-family: serif; }"
HTML_LINKS = ('<link rel="stylesheet" href="style.css">', '<img src="img/scan.png">', '<img src="./img/scan.png#x">',
              '<img src="../secret.png">', '<img src="link.png">', '<img src="https://example.invalid/track.png">',
              '<img src="//example.invalid/x.png">', '<img src="/etc/secret.png">', '<img src="%2e%2e/secret.png">',
              '<script src="app.js"></script>')


class Zip(unittest.TestCase):
    """(Task 8) GET …/doc-zip?docs=a,b,c: a viewer's; several documents as one zip, streamed a file at a time, each
    named by documents.file_name (a name met again numbered), each logged as opened once a session; at most 200, every
    one of the profile's (404 naming none), its file there."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password=DETAILS_PW)[0]
        cls.uid = {"robin": ROBIN["id"]}
        for n in ("eddie", "vera", "stan"):
            r = db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()
            cls.uid[n] = r["id"] if r else accounts.create(db, n, password=DETAILS_PW)[0]
        cls.pid = prof.create_profile(db, "Mo (fictional)", owner_id=cls.uid["robin"])
        for n, role in DETAILS_ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (cls.uid[n], cls.pid, role))
        events = [{"id": 1, "t": ZIP_DAY + "T09:00:00", "k": "letter", "title": "Letter", "key": "fhir:DocumentReference/zl-1"},
                  {"id": 2, "t": ZIP_DAY + "T10:00:00", "k": "letter", "title": "Letter", "key": "fhir:DocumentReference/zl-2"},
                  *({"id": 3 + i, "t": ZIP_DAY + f"T1{i + 1}:00:00", "k": "note", "title": t, "key": f"fhir:DocumentReference/zh-{i}"}
                    for i, t in enumerate(HOSTILE)),
                  {"id": 9, "t": ZIP_DAY + "T18:00:00", "k": "letter", "title": "Lost letter", "key": "fhir:DocumentReference/zg-1"}]
        files = {"a.pdf": LETTER_A, "b.pdf": LETTER_B,
                 **{f"h{i}.txt": f"A fictional note {i}, plain text.".encode() for i in range(len(HOSTILE))},
                 "lost.pdf": b"%PDF-1.4 a fictional letter whose file goes missing"}
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "zip-set"), events, files))
        by_event = {d["events"][0]: d["doc"] for d in documents.listing(db, cls.pid)["docs"]}
        served = json.loads(records.served(db, cls.pid))["events"]
        first = lambda title: min(e["id"] for e in served if e.get("title", "").strip() == title.strip())
        letters = sorted(e["id"] for e in served if e.get("title") == "Letter")
        cls.a, cls.b = by_event[letters[0]], by_event[letters[1]]
        cls.hostile = [by_event[first(t)] for t in HOSTILE]
        cls.lost = by_event[first("Lost letter")]
        cls.theirs = prof.create_profile(db, "Stan's zip (fictional)", owner_id=cls.uid["stan"])
        prof.import_dataset(db, cls.theirs, dataset(os.path.join(TMP, "zip-theirs"),
                            [{"id": 1, "t": ZIP_DAY + "T09:00:00", "k": "letter", "title": "Stan's letter", "key": "fhir:DocumentReference/zs-1"}],
                            {"s.pdf": b"%PDF-1.4 a fictional letter of stan's"}))
        cls.their_doc = documents.listing(db, cls.theirs)["docs"][0]["doc"]
        cls.c = {}
        for n in DETAILS_ROLES:
            cls.c[n] = cls.login(n)

    @staticmethod
    def login(n):
        c = TestClient(main.app)
        r = c.post("/api/login", json={"username": n, "password": DETAILS_PW}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def get(self, who, path, pid=None):
        c = (self.c[who] if isinstance(who, str) else who) if who else TestClient(main.app)
        return c.get(f"/api/profiles/{pid or self.pid}{path}", headers=H)

    def opened(self):
        return [r["item"] for r in db.execute("SELECT item FROM activity WHERE profile_id=? AND action='document' ORDER BY id", (self.pid,))]

    def test_two_named_and_numbered(self):
        r = self.get("vera", f"/doc-zip?docs={self.a},{self.b}")   # two documents titled "Letter" of 2026-10-26
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), ["2026-10-26 Letter.pdf", "2026-10-26 Letter (2).pdf"])
            self.assertEqual(z.read("2026-10-26 Letter.pdf"), LETTER_A)
            self.assertEqual(z.read("2026-10-26 Letter (2).pdf"), LETTER_B)
            self.assertEqual(z.getinfo("2026-10-26 Letter.pdf").compress_type, zipfile.ZIP_STORED)
        self.assertIn("attachment;", r.headers["content-disposition"])
        self.assertIn("Documents ", r.headers["content-disposition"])
        r = self.get("vera", f"/doc-zip?docs={self.b},{self.a},{self.b}")   # in the order asked, a repeat once
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), ["2026-10-26 Letter.pdf", "2026-10-26 Letter (2).pdf"])
            self.assertEqual(z.read("2026-10-26 Letter.pdf"), LETTER_B)

    def test_zip_names_are_the_servers(self):
        r = self.get("robin", "/doc-zip?docs=" + ",".join(self.hostile))
        self.assertEqual(r.status_code, 200, r.text)
        listed = records.document_list(db, self.pid)[1]
        want = [documents.file_name(listed[d]["title"], listed[d]["t"], "txt") for d in self.hostile]
        out = os.path.join(TMP, "zip-out")
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), want)
            for n in z.namelist():
                self.assertNotIn("/", n)
                self.assertNotIn("\\", n)
                self.assertNotIn("..", n)
                self.assertFalse(n.startswith((".", " ")), n)
                self.assertFalse(any(ord(c) < 32 for c in n), n)
                self.assertLessEqual(len(n), documents.STEM_MAX + len(".txt"))
                self.assertEqual(z.getinfo(n).compress_type, zipfile.ZIP_DEFLATED, "text is compressed")
            z.extractall(out)
        for root, _, names in os.walk(out):
            self.assertEqual(root, out, "nothing lands outside the folder or below it")
            self.assertEqual(sorted(names), sorted(want))

    def test_zip_names_numbered(self):
        listed = {"p": {"title": "Scan", "t": ZIP_DAY}, "q": {"title": "scan", "t": ZIP_DAY}, "r": {"title": "Scan (2)", "t": ZIP_DAY},
                  "s": {"title": None, "t": None}}
        got = doccat.zip_names(listed, ["p", "q", "r", "s"], {"p": "pdf", "q": "pdf", "r": "pdf", "s": "bin!"})
        self.assertEqual(got, [("p", "2026-10-26 Scan.pdf"), ("q", "2026-10-26 scan (2).pdf"),
                               ("r", "2026-10-26 Scan (2) (2).pdf"), ("s", "Document")])

    def test_each_is_logged_opened_once(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM activity WHERE profile_id=?", (self.pid,))
        c = self.login("vera")   # a session of its own: once a session
        self.assertEqual(self.get(c, f"/doc-zip?docs={self.a},{self.b}").status_code, 200)
        self.assertEqual(self.opened(), [self.a, self.b])
        self.assertEqual(self.get(c, f"/doc-zip?docs={self.a},{self.b}").status_code, 200)
        self.assertEqual(self.opened(), [self.a, self.b], "the same zip again: no more")
        detail = [json.loads(crypto.dec(r["detail"])) for r in db.execute(
            "SELECT detail FROM activity WHERE profile_id=? AND action='document' ORDER BY id", (self.pid,))]
        self.assertEqual(detail, [{"title": "Letter"}, {"title": "Letter"}])

    def test_streamed_a_piece_at_a_time(self):   # never every file in memory: each file's pieces handed on as read
        paths = []
        for i in range(2):
            path = os.path.join(TMP, f"zip-big-{i}.bin")
            with crypto.StreamWriter(path) as w:
                for _ in range(3):
                    w.write(os.urandom(crypto.CHUNK))
            paths.append((f"big {i}.bin", path, "bin"))
        pieces = [len(p) for p in doccat.zip_stream(paths)]
        self.assertGreater(sum(pieces), 6 * crypto.CHUNK)
        self.assertLess(max(pieces), 2 * crypto.CHUNK, "no piece holds a whole file")

    def test_refusals(self):
        many = ",".join(f"d{i}" for i in range(201))
        r = self.get("vera", f"/doc-zip?docs={many}")
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Choose at most 200 documents to download at once."))
        self.assertEqual(self.get("stan", f"/doc-zip?docs={self.a}").status_code, 404)
        r = self.get("vera", f"/doc-zip?docs={self.a},{self.their_doc}")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, doccat.NO_SUCH))
        self.assertNotIn(self.their_doc, r.text, "naming none")
        r = self.get("vera", "/doc-zip?docs=")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, doccat.NO_SUCH))
        self.assertEqual(self.get(None, f"/doc-zip?docs={self.a}").status_code, 401)
        self.assertEqual(self.get("vera", f"/doc-zip?docs={self.their_doc}", pid=self.theirs).status_code, 404)

    def html_profile(self, name, links):
        """A profile of robin's holding one HTML record, "page/visit.html", linking links, with a picture and a
        stylesheet beside it and a picture outside its folder (and a link inside it pointing there): the doc."""
        folder = os.path.join(TMP, name)
        os.makedirs(os.path.join(folder, "page", "img"), exist_ok=True)
        html = "<html><head>" + "".join(links) + "</head><body><p>A fictional visit summary.</p></body></html>"
        dataset(folder, [{"id": 1, "t": ZIP_DAY + "T09:00:00", "k": "note", "title": "Visit summary",
                          "key": f"fhir:DocumentReference/{name}"}], {"page/visit.html": html.encode()})
        for rel, data in ((("page", "img", "scan.png"), HTML_PNG), (("page", "style.css"), HTML_CSS),
                          (("secret.png",), b"\x89PNG a fictional picture outside the record's folder")):
            with open(os.path.join(folder, *rel), "wb") as f:
                f.write(data)
        if not os.path.lexists(os.path.join(folder, "page", "link.png")):
            os.symlink(os.path.join(folder, "secret.png"), os.path.join(folder, "page", "link.png"))
        pid = prof.create_profile(db, f"Mo's {name} (fictional)", owner_id=self.uid["robin"])
        prof.import_dataset(db, pid, folder)
        return pid, documents.listing(db, pid)["docs"][0]["doc"]

    def test_an_html_record_carries_its_pictures_and_styles(self):   # #1881
        pid, doc = self.html_profile("zip-html", HTML_LINKS)
        r = self.get("robin", f"/doc-zip?docs={doc}", pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        top = "2026-10-26 Visit summary"
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(sorted(z.namelist()), sorted([f"{top}/{top}.html", f"{top}/img/scan.png", f"{top}/style.css"]),
                             "the pictures and styles at the paths its links resolve to; nothing outside its folder")
            self.assertEqual(z.read(f"{top}/img/scan.png"), HTML_PNG)
            self.assertEqual(z.read(f"{top}/style.css"), HTML_CSS)
            self.assertIn(b"A fictional visit summary.", z.read(f"{top}/{top}.html"))
            out = os.path.join(TMP, "zip-html-out")
            z.extractall(out)
        for root, _, names in os.walk(out):
            self.assertTrue(root == out or root.startswith(os.path.join(out, top)), root)
            self.assertNotIn("secret.png", names)

    def test_an_html_parts_name_is_safe(self):   # #1881: a part's name from an imported folder, kept only when plain
        for rel in ("img/scan.png", "style.css", "a b/c-d_e.png"):
            self.assertTrue(doccat._safe_part(rel), rel)
        for rel in ("../x.png", "./x.png", "a//x.png", ".hidden.png", "a\\..\\x.png", "c:x.png", "a\nb.png", "a\x7fb.png", "",
                    "con.png", "img/NUL", "Aux.css", "com1.png", "lpt9 .png", "x.png.", "img /x.png", "a<b.png",
                    'a"b.png', "a|b.png", "a*b.png", "a?b.png", "a>b.png"):
            self.assertFalse(doccat._safe_part(rel), rel)

    def test_two_same_titled_html_records_get_their_own_folders(self):   # #1881: " (2)" folders
        folder = os.path.join(TMP, "zip-html-two")
        for sub in ("p1", "p2"):
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        page = b'<html><link rel="stylesheet" href="style.css"><p>A fictional visit summary.</p></html>'
        events = [{"id": i, "t": ZIP_DAY + "T09:00:00", "k": "note", "title": "Visit summary", "key": f"fhir:DocumentReference/zh2-{i}"}
                  for i in (1, 2)]
        dataset(folder, events, {"p1/visit.html": page, "p2/visit.html": page})
        for sub in ("p1", "p2"):
            with open(os.path.join(folder, sub, "style.css"), "wb") as f:
                f.write(f"/* {sub} */".encode())
        pid = prof.create_profile(db, "Mo's two pages (fictional)", owner_id=self.uid["robin"])
        prof.import_dataset(db, pid, folder)
        docs = sorted(documents.listing(db, pid)["docs"], key=lambda d: d["events"][0])
        r = self.get("robin", "/doc-zip?docs=" + ",".join(d["doc"] for d in docs), pid=pid)
        self.assertEqual(r.status_code, 200, r.text)
        top, two = "2026-10-26 Visit summary", "2026-10-26 Visit summary (2)"
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), [f"{top}/{top}.html", f"{top}/style.css", f"{two}/{two}.html", f"{two}/style.css"])
            self.assertNotEqual(z.read(f"{top}/style.css"), z.read(f"{two}/style.css"), "each its own")

    def test_an_html_folder_never_takes_a_top_level_files_name(self):   # #1881
        named = [("f", "2026-10-26 Visit summary"), ("h", "2026-10-26 Visit summary.html")]
        page = os.path.join(TMP, "zip-html", "page", "visit.html")
        if not os.path.isfile(page):
            self.html_profile("zip-html", HTML_LINKS)
        found = {"f": {"path": page, "ext": "bin!"}, "h": {"path": page, "ext": "html"}}
        got = [n for n, _, _ in doccat.zip_files(named, found)]
        two = "2026-10-26 Visit summary (2)"
        self.assertEqual(got, ["2026-10-26 Visit summary", f"{two}/2026-10-26 Visit summary.html", f"{two}/style.css",
                               f"{two}/img/scan.png"], "its parts in the order the page links them")

    def test_html_assets_count_toward_the_zips_files(self):   # #1881: a record's pictures count as files of the zip
        pid, doc = self.html_profile("zip-html-cap", HTML_LINKS)
        with mock.patch.object(doccat, "ZIP_FILES_MOST", 2):   # weakened: a small cap, so three files are over it
            r = self.get("robin", f"/doc-zip?docs={doc}", pid=pid)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "These documents hold more than 2 files with their pictures "
                                                                    "and styles. Choose fewer to download at once."))
        with mock.patch.object(doccat, "ZIP_FILES_MOST", 3):   # weakened: exactly at the cap is allowed
            self.assertEqual(self.get("robin", f"/doc-zip?docs={doc}", pid=pid).status_code, 200)

    def test_a_missing_file(self):
        row = db.execute("SELECT path FROM documents WHERE id=?", (self.lost,)).fetchone()
        os.remove(crypto.dec(row["path"]))
        r = self.get("vera", f"/doc-zip?docs={self.a},{self.lost}")
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "Document not found."))



EX_DAY = "2026-09-08"


def export_zip(data, settings_file=None, extra=None):
    """An export's zip made by hand (an older version's, or a damaged one): data.json, settings.json, a README."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("data.json", json.dumps(data))
        z.writestr("settings.json", json.dumps(settings_file or {}))
        z.writestr("README.txt", "Sanguity export: fictional")
        for name, raw in (extra or {}).items():
            z.writestr(name, raw)
    buf.seek(0)
    return buf


class ExportRestore(unittest.TestCase):
    """(Task 9) Export everything carries the catalogue (data.json's docCatalog, each row by its record's key and its
    tags by name) and the profile's tags (docTags), and loading it puts them back: tags matched by name, made where
    missing; a row here already left as it is. An older export's key documents (settings.json's keyDocs) land in the
    catalogue. A damaged part is refused whole, in words. A share link carries none of it."""

    @classmethod
    def setUpClass(cls):
        if not ROBIN:
            ROBIN["id"] = accounts.create(db, "robin", password=DETAILS_PW)[0]
        cls.pid = prof.create_profile(db, "Jo (fictional)", owner_id=ROBIN["id"])
        cls.events = [{"id": 1, "t": EX_DAY + "T09:00:00", "k": "document", "title": "Power of attorney", "key": "fhir:DocumentReference/ex-poa"},
                      {"id": 2, "t": EX_DAY + "T10:00:00", "k": "letter", "title": "Referral letter", "key": "fhir:DocumentReference/ex-ref"},
                      {"id": 3, "t": EX_DAY + "T11:00:00", "k": "letter", "title": "Crown estimate", "key": "fhir:DocumentReference/ex-crown"}]
        prof.import_dataset(db, cls.pid, dataset(os.path.join(TMP, "export-set"), cls.events,
                            {"poa.pdf": b"%PDF-1.4 a fictional power of attorney", "ref.pdf": b"%PDF-1.4 a fictional referral",
                             "crown.pdf": b"%PDF-1.4 a fictional estimate"}))
        with dbm.transaction(db):
            cls.dental = doccat.make_tag(db, cls.pid, "Dental", 2)["id"]
            cls.legal = doccat.make_tag(db, cls.pid, "Legal", 5)["id"]
            doccat.put(db, cls.pid, "fhir:DocumentReference/ex-poa",
                       {"kind": "key", "keyKind": "poa", "kept": "Blue folder", "filed": True, "tags": [cls.legal]}, ROBIN["id"])
            doccat.put(db, cls.pid, "fhir:DocumentReference/ex-ref", {"kind": "other", "filed": False}, None)   # in the Inbox
            doccat.put(db, cls.pid, "fhir:DocumentReference/ex-crown",
                       {"kind": "letter", "from": "Dr. Lin (fictional)", "note": "Line one\nLine two", "filed": True,
                        "tags": [cls.dental, cls.legal]}, ROBIN["id"])
        cls.c = TestClient(main.app, base_url="http://testserver")
        assert cls.c.post("/api/login", json={"username": "robin", "password": DETAILS_PW}, headers=H).status_code == 200

    def exported(self):
        r = self.c.get(f"/api/profiles/{self.pid}/export", headers=H)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.content

    @staticmethod
    def docs_by_title(pid):
        """Each served document's catalogue, its tags by name, by its title."""
        data = json.loads(records.served(db, pid))
        names = {t["id"]: t["name"] for t in data.get("docTags") or []}
        return {e["title"]: {**e["doc"], "tags": [names[t] for t in e["doc"]["tags"]]}
                for e in data["events"] if isinstance(e.get("doc"), dict)}

    def test_the_export_holds_them(self):
        with zipfile.ZipFile(io.BytesIO(self.exported())) as z:
            data = json.loads(z.read("data.json"))
        self.assertEqual(data["docTags"], [{"name": "Dental", "colour": 2}, {"name": "Legal", "colour": 5}])
        self.assertEqual(data["docCatalog"], [
            {"key": "fhir:DocumentReference/ex-poa", "kind": "key", "keyKind": "poa", "kept": "Blue folder", "filed": True, "tags": ["Legal"]},
            {"key": "fhir:DocumentReference/ex-ref", "kind": "other", "filed": False},
            {"key": "fhir:DocumentReference/ex-crown", "kind": "letter", "from": "Dr. Lin (fictional)", "note": "Line one\nLine two",
             "filed": True, "tags": ["Dental", "Legal"]}])
        self.assertEqual(doccat.for_export(db, self.pid), (data["docCatalog"], data["docTags"]))
        self.assertEqual(export.brings(data).get("docCatalog"), 3)

    def test_round_trip_into_a_new_profile(self):
        new = prof.create_profile(db, "Jo again (fictional)", owner_id=ROBIN["id"])
        export.import_archive(db, new, io.BytesIO(self.exported()))
        self.assertEqual(doccat.for_export(db, new), doccat.for_export(db, self.pid))
        self.assertEqual(self.docs_by_title(new), self.docs_by_title(self.pid))
        self.assertEqual(self.docs_by_title(new)["Referral letter"], {"kind": "other", "filed": False, "tags": []}, "still in the Inbox")
        self.assertEqual(self.docs_by_title(new)["Power of attorney"]["kind"], "key")
        card = keydocs.on_card(json.loads(records.served(db, new)))
        self.assertEqual([x["line"] for x in card], ["Healthcare power of attorney: on file (kept at Blue folder)"])
        # loaded again over itself: every row and tag here already, none twice
        data = json.loads(zipfile.ZipFile(io.BytesIO(self.exported())).read("data.json"))
        with dbm.transaction(db):
            n = export.restore(db, new, data, lambda f: None, [])
        self.assertEqual((n["docCatalog"], n["docTags"]), (0, 0))
        self.assertGreaterEqual(n["here"], 3)
        self.assertEqual(doccat.for_export(db, new), doccat.for_export(db, self.pid))

    def test_tags_are_matched_by_name_and_a_row_here_is_kept(self):
        new = prof.create_profile(db, "Jo, kept (fictional)", owner_id=ROBIN["id"])
        prof.import_dataset(db, new, dataset(os.path.join(TMP, "export-set-2"), self.events,
                            {"poa.pdf": b"%PDF-1.4 a fictional power of attorney", "ref.pdf": b"%PDF-1.4 a fictional referral",
                             "crown.pdf": b"%PDF-1.4 a fictional estimate"}))
        with dbm.transaction(db):
            mine = doccat.make_tag(db, new, "DENTAL", 7)["id"]
            doccat.put(db, new, "fhir:DocumentReference/ex-ref", {"kind": "letter", "filed": True}, ROBIN["id"])
        with zipfile.ZipFile(io.BytesIO(self.exported())) as z:
            data = json.loads(z.read("data.json"))
        with dbm.transaction(db):
            n = export.restore(db, new, {"docCatalog": data["docCatalog"], "docTags": data["docTags"]}, lambda f: None, [])
        self.assertEqual((n["docCatalog"], n["docTags"]), (2, 1), "Legal made; DENTAL is Dental's")
        self.assertEqual([(t["name"], t["colour"]) for t in doccat.tags(db, new)], [("DENTAL", 7), ("Legal", 5)])
        self.assertEqual(doccat.row(db, new, "fhir:DocumentReference/ex-ref")["body"], {"kind": "letter", "filed": True}, "the profile's own kept")
        crown = doccat.row(db, new, "fhir:DocumentReference/ex-crown")["body"]
        self.assertEqual(crown["tags"][0], mine)

    def test_a_tag_named_only_by_a_row_is_made(self):
        new = prof.create_profile(db, "Jo, made (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            n = export.restore(db, new, {"docCatalog": [{"key": "k-made", "kind": "letter", "tags": ["  Eye   care ", "eye CARE"]}]},
                               lambda f: None, [])
        self.assertEqual(n["docCatalog"], 1)
        self.assertEqual([(t["name"], t["colour"]) for t in doccat.tags(db, new)], [("Eye care", 0)])
        self.assertEqual(len(doccat.row(db, new, "k-made")["body"]["tags"]), 1)

    def test_an_old_export_with_keydocs_in_settings(self):
        new = prof.create_profile(db, "Jo, older (fictional)", owner_id=ROBIN["id"])
        data = {"events": [{"id": 1, "t": EX_DAY + "T09:00:00", "k": "document", "title": "Power of attorney", "key": "fhir:DocumentReference/old-poa"}],
                "details": {}, "labs": [], "costs": []}
        export.import_archive(db, new, export_zip(data, {"keyDocs": {"fhir:DocumentReference/old-poa": {"kind": "poa", "kept": ""}}}))
        self.assertEqual(doccat.row(db, new, "fhir:DocumentReference/old-poa")["body"], {"kind": "key", "keyKind": "poa", "filed": True})
        self.assertEqual(settings.stored(db, "profile", new).get("keyDocs"), {})

    def test_a_damaged_part_is_refused_whole(self):
        with self.assertRaises(ValueError) as r:
            export.check_parts({"docCatalog": [{"key": "k", "kind": "memo"}]})
        self.assertEqual(str(r.exception), "The export's document catalogue entry 1 can't be loaded: A document's Kind is one of the list.")
        for part, why in (({"docCatalog": [{"key": "k", "tags": ["x" * 61]}]},
                           "The export's document catalogue entry 1 can't be loaded: A tag's name is 1 to 60 characters."),
                          ({"docCatalog": [{"key": "k", "tags": [f"t{i}" for i in range(51)]}]},
                           "The export's document catalogue entry 1 can't be loaded: A document has at most 50 tags."),
                          ({"docCatalog": [{"key": "", "kind": "letter"}]},
                           "The export's document catalogue entry 1 can't be loaded: its key isn't text of at most 4000 characters."),
                          ({"docCatalog": [{"key": "k", "tags": [3]}]},
                           "The export's document catalogue entry 1 can't be loaded: A tag's name is 1 to 60 characters."),
                          ({"docCatalog": ["k"]}, "The export's document catalogue entry 1 can't be loaded: it isn't an object."),
                          ({"docTags": [{"name": "Dental", "colour": 12}]},
                           "The export's document tag 1 can't be loaded: A tag's colour is one of the 12."),
                          ({"docTags": [{"name": "", "colour": 1}]},
                           "The export's document tag 1 can't be loaded: A tag's name is 1 to 60 characters."),
                          ({"docTags": "Dental"}, "The export's docTags isn't a list, so it can't be loaded.")):
            with self.assertRaises(ValueError, msg=part) as r:
                export.check_parts(part)
            self.assertEqual(str(r.exception), why)
        # a damaged part refuses the whole zip, before anything is loaded
        new = prof.create_profile(db, "Jo, damaged (fictional)", owner_id=ROBIN["id"])
        data = {"events": [{"id": 1, "t": EX_DAY + "T09:00:00", "k": "document", "title": "Scan", "key": "k"}], "details": {},
                "labs": [], "costs": [], "docCatalog": [{"key": "k", "kind": "memo"}]}
        with self.assertRaises(ValueError):
            export.import_archive(db, new, export_zip(data))
        self.assertIsNone(records.served(db, new))

    def test_too_many_key_documents_or_tags_are_refused_in_words(self):
        many = {"docCatalog": [{"key": f"k{i}", "kind": "key", "keyKind": "dnr"} for i in range(keydocs.MOST + 1)]}
        with self.assertRaises(ValueError) as r:
            export.check_parts(many)
        self.assertEqual(str(r.exception), "The export has 101 key documents, and a profile keeps at most 100 key documents. "
                                           "Remove some in the profile it came from, then export it again.")
        tags = {"docTags": [{"name": f"Tag {i}", "colour": 1} for i in range(doccat.MAX_TAGS + 1)]}
        with self.assertRaises(ValueError) as r:
            export.check_parts(tags)
        self.assertEqual(str(r.exception), "The export has 201 document tags, and a profile keeps at most 200 document tags. "
                                           "Remove some in the profile it came from, then export it again.")
        named = {"docCatalog": [{"key": f"k{i}", "tags": [f"Tag {j}" for j in range(i * 50, i * 50 + 50)]} for i in range(4)],
                 "docTags": [{"name": "One more", "colour": 3}]}   # 200 named by rows alone, and one in the list
        with self.assertRaises(ValueError) as r:
            export.check_parts(named)
        self.assertEqual(str(r.exception), "The export has 201 document tags, and a profile keeps at most 200 document tags. "
                                           "Remove some in the profile it came from, then export it again.")
        # with the profile's own, past the cap: refused, nothing kept
        new = prof.create_profile(db, "Jo, full (fictional)", owner_id=ROBIN["id"])
        with dbm.transaction(db):
            for i in range(keydocs.MOST - 1):
                doccat.put(db, new, f"mine{i}", {"kind": "key", "keyKind": "dnr", "filed": True}, None)
        two = {"docCatalog": [{"key": f"theirs{i}", "kind": "key", "keyKind": "polst"} for i in range(2)]}
        with self.assertRaises(ValueError) as r:
            with dbm.transaction(db):
                export.restore(db, new, two, lambda f: None, [])
        self.assertEqual(str(r.exception), "At most 100 key documents.")
        self.assertIsNone(doccat.row(db, new, "theirs0"))
        with dbm.transaction(db):   # one more fits; one here already isn't counted again
            n = export.restore(db, new, {"docCatalog": two["docCatalog"][:1] + [{"key": "mine0", "kind": "key", "keyKind": "dnr"}]},
                               lambda f: None, [])
        self.assertEqual((n["docCatalog"], n["here"]), (1, 1))

    def test_share_links_carry_none(self):
        from server import docrules, share_links
        with dbm.transaction(db):   # (documents 4, #1402) a rule, what it set and a suggestion: none of them either
            rule = docrules.make(db, self.pid, {"match": "phrase", "words": "Example Health Plan", "tags": [self.dental]}, ROBIN["id"])
            ref = doccat.row(db, self.pid, "fhir:DocumentReference/ex-ref")["body"]
            doccat.put(db, self.pid, "fhir:DocumentReference/ex-ref",
                       {**ref, "suggest": {"title": "Example Health Plan letter"}, "ruled": {"tags": {str(self.dental): rule}}}, None)
            token, _ = share_links.create(db, self.pid, {"id": ROBIN["id"], "username": "robin"}, "",
                                          {"sections": list(share_links.SECTION_IDS), "labs": [], "from": None, "to": None}, 24)
        try:
            link = share_links.find(db, token)
            view = json.dumps(share_links.build(db, link, today=EX_DAY))
            for word in ('"doc"', "docTags", "keyDoc", "/documents/", "Blue folder", "Dr. Lin", "Line one", "Dental", "Legal",
                         "Example Health Plan", "ruled", "suggest", "docRules"):
                self.assertNotIn(word, view)
        finally:
            with dbm.transaction(db):
                docrules.delete(db, self.pid, rule)
                doccat.put(db, self.pid, "fhir:DocumentReference/ex-ref", ref, None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
