#!/usr/bin/env python3
"""The documents' catalogue (documents 3, #1401): schema step DOC-2's doc_catalog (one row a document, found by a keyed
hash of its record's key, so a re-pull or an undo-and-redo keeps it), doc_tags and doc_links (linked records, a later
slice); the catalogue's tags, the Key documents' move into it, and export and restore. Fictional data only.

  python3 tests/test_doc_catalog.py
"""
import contextlib, io, json, os, sqlite3, sys, tempfile, unittest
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

from server import accounts, atrest, config, crypto, db as dbm, doccat, documents, edits, keydocs, main, ocr, profiles as prof, records  # noqa: E402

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
        with dbm.transaction(db):
            doccat.put(db, pid, edits.key_of(visit), {"kind": "lab", "note": "Bitewing films."}, None)
        want = {"kind": "lab", "note": "Bitewing films.", "tags": []}
        self.assertEqual((self.served("Dental visit", pid)["doc"], self.served("Visit letter", pid)["doc"]), (want, want))
        self.assertEqual([d["kind"] for d in documents.listing(db, pid)["docs"]], ["lab"])

    def test_the_setting_marks_are_read_until_moved(self):
        """(until documents 3's Task 4 moves them) a mark still in the keyDocs setting reads as a row of Kind "key"."""
        from server import settings
        e = self.doc("Form attached")
        with dbm.transaction(db):
            settings.put(db, "keyDocs", {edits.key_of(e): {"kind": "poa", "kept": ""}}, "profile", self.pid)
        try:
            got = self.served("Form attached")
            self.assertEqual((got["keyDoc"], got["doc"]), ({"kind": "poa", "kept": ""}, {"kind": "key", "keyKind": "poa", "tags": []}))
            self.assertEqual(keydocs.marks(db, self.pid), {edits.key_of(e): {"kind": "poa", "kept": ""}})
        finally:
            with dbm.transaction(db):
                settings.put(db, "keyDocs", {}, "profile", self.pid)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
