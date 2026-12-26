#!/usr/bin/env python3
"""The phone app's Add (server/phone_add.py): files it leaves in its temporary folder become one import, read, saved and
undone through the engine's own routes, by a caller in its own process.

- Whatever ends it (a refusal, a full phone, a stop at any step, seen from the next start), no plain copy, upload or half an
  import is left, and an import that was being read says what it was.
- The files are the only thing taken from disk: no link, no folder, none but those named; a name is only shown.
- One file is read at a time, and a reading can be stopped.
- Undo takes back an import's records, and puts the corrections, same-result decisions and marks back as they were, on
  records that were there before too, whatever the order imports are undone in (server/phone_undo.py). What else it takes back
  is tests/test_phone_undo.py's.

Fictional data only.

  python3 tests/test_phone_add.py
"""
import atexit, contextlib, errno, inspect, io, itertools, json, logging, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_mode as mode   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)

from server import atrest, config, crypto, crossmatch, csvmap, db as dbm, edits, history, jobs, main, med_reminders, phone, phone_add, phone_undo   # noqa: E402
from server import export, labmap, oop, reader, records, routes_phone_add, rowprint, sandbox, unitchoices, uploads   # noqa: E402
import given   # noqa: E402

TMP = mode.TMP
atexit.register(shutil.rmtree, TMP, True)
PLAIN = os.path.join(TMP, "temporary")   # the app's temporary folder
os.makedirs(PLAIN)
ADDING = os.path.join(PLAIN, "adding")
IMPORTERS = os.path.join(ROOT, "tests", "fixtures", "importers")
CSV = b"Date,Test,Result,Unit,Range\n2025-04-01,Ferritin,41,ng/mL,20-200\n2025-05-01,Ferritin,44,ng/mL,20-200\n"
CSV_B = b"Date,Test,Result,Unit,Range\n2025-06-01,Glucose,91,mg/dL,70-99\n"
inside = mode.inside
FULL = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def setUpModule():
    tempfile.tempdir = PLAIN
    logging.getLogger("sanguity").setLevel(logging.CRITICAL)   # failures are expected here
    sandbox.reader = reader.in_thread   # as the phone app sets it
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()
    sandbox.reader, tempfile.tempdir = None, None


def folder_files(folder):
    out = {}
    for top, _, names in os.walk(folder):
        for n in names:
            with open(os.path.join(top, n), "rb") as f:
                out[os.path.relpath(os.path.join(top, n), folder)] = f.read()
    return out


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return out.getvalue()


MYCHART = zipped(folder_files(os.path.join(IMPORTERS, "epic-mychart", "willowbrook-export")))
PDF = next(raw for name, raw in sorted(folder_files(os.path.join(IMPORTERS, "pdf-labs", "quest")).items()) if name.endswith(".pdf"))


def picture(path):
    with open(path, "rb") as f:
        return f.read()


def leave(files):
    """Plain copies as the app leaves them."""
    os.makedirs(ADDING, exist_ok=True)
    for n, raw in enumerate(files):
        with open(os.path.join(ADDING, str(n)), "wb") as f:
            f.write(raw)


def new_profile():
    return inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]


def sent(pid, files, once=None):
    """files ({name: bytes}, or pairs) left and added: the answer. once: the request's key."""
    pairs = list(files.items() if isinstance(files, dict) else files)
    leave([raw for _, raw in pairs])
    return inside("POST", f"/api/profiles/{pid}/phone/add", {"names": [name for name, _ in pairs]}, {"x-sanguity-once": once} if once else None)


def job(pid, jid):
    return inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()


def ended(pid, jid, *states):
    """The job once it's in one of states (or over)."""
    end = time.monotonic() + 60
    while (j := job(pid, jid))["state"] not in (*states, "done", "failed", "discarded"):
        if time.monotonic() > end:
            raise AssertionError(j)
        time.sleep(0.02)
    settled(jid)
    return j


def settled(jid):
    """Its import's thread is through with it: the files of one that ends go after its state says so. (For 10 seconds: a test may hold it.)"""
    end = time.monotonic() + 10
    while jid in jobs._ips and time.monotonic() < end:
        time.sleep(0.01)


def pressed(pid, jid):
    """Add pressed at the review there is now: the answer."""
    at = f"/api/profiles/{pid}/jobs/{jid}"
    return inside("POST", at + "/add", {"mark": inside("GET", at + "/review").json()["mark"]})


def saved(pid, jid):
    """Add pressed at the review, with no question open."""
    r = pressed(pid, jid)
    assert r.status_code == 200, r.body
    return ended(pid, jid)


def undone(pid, iid):
    return inside("POST", f"/api/profiles/{pid}/imports/{iid}/undo")


def sealed_files(pid):
    base = os.path.join(TMP, "profiles", str(pid), "uploads")
    return [os.path.join(top, n) for top, _, names in os.walk(base) for n in names]


def held(pid):
    """The uploads the profile has."""
    with mode.database() as db:
        return [tuple(r) for r in db.execute("SELECT id, state FROM uploads WHERE profile_id=? AND state != 'discarded'", (pid,))]


class Named(unittest.TestCase):
    """What the list of imports calls one: its kind, and the name of the file that was picked."""

    def add(self, pid, name):
        jid = sent(pid, {name: CSV}).json()["id"]
        ended(pid, jid, "preview")
        return saved(pid, jid)

    def listed(self, pid):
        return [(e["label"], e["file"], e["state"]) for e in inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]]

    def test_the_file_picked(self):
        pid = new_profile()
        j = self.add(pid, "My results.csv")
        self.assertEqual(self.listed(pid), [("Lab results spreadsheet", "My results.csv", "active")])
        with mode.database() as db:
            kept = db.execute("SELECT COUNT(*) FROM import_undos WHERE profile_id=?", (pid,)).fetchone()[0]
        r = undone(pid, j["import_id"])
        self.assertEqual((r.status_code, r.json()["file"], kept), (200, "My results.csv", 0))
        self.assertEqual(self.listed(pid), [("Lab results spreadsheet", "My results.csv", "undone")])
        with mode.database() as db:   # (its entry isn't given the name: it's the job's)
            entry, = db.execute("SELECT entry FROM import_undos WHERE profile_id=?", (pid,)).fetchone()
        self.assertNotIn("file", json.loads(crypto.dec(entry)))

    def test_whatever_its_job_says(self):
        pid = new_profile()
        j = self.add(pid, "a.csv")
        for title, want in (("C:\\Users\\me\\x/y/a\u202eb\nc.csv", "ab c.csv"), ("x" * 300, "x" * 199 + "…"), ("folder/", None), (["a"], None), ({"a": 1}, None), (None, None), (5, None)):
            with mode.database() as db:
                db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps({"title": title})), j["id"]))
            self.assertEqual([f for _, f, _ in self.listed(pid)], [want], repr(title)[:40])
        for raw in ("v1:scrap", crypto.enc("[1]"), None):
            with mode.database() as db:
                db.execute("UPDATE jobs SET summary=? WHERE id=?", (raw, j["id"]))
            self.assertEqual([f for _, f, _ in self.listed(pid)], [None], raw)

    def test_a_payments_files_long_number(self):
        pid, other = new_profile(), new_profile()
        jid = self.add(pid, "a.csv")["id"]
        with mode.database() as db:
            db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps({"title": "card 1234567890123456.csv"})), jid))
            self.assertEqual(history._file(db, pid, {"job": jid, "format": "payments-csv"}), "card …3456.csv")
            self.assertIsNone(history._file(db, other, {"job": jid, "format": "csv"}))   # (another profile's)

    def test_typed_and_scanned(self):
        self.assertEqual(history.label("documents", "manual"), "Scanned page")
        self.assertEqual(history.label("manual", "manual"), "Typed in")
        pid = new_profile()
        sent_ = {"kind": "labs", "day": "2026-01-05", "rows": [{"test": "Ferritin", "value": "40", "unit": "ng/mL"}]}
        at = f"/api/profiles/{pid}/phone/type"
        r = inside("POST", at, {**sent_, "save": True, "mark": inside("POST", at, sent_).json()["mark"]})
        self.assertEqual(r.status_code, 201, r.body)
        self.assertEqual(self.listed(pid), [("Typed in", None, "active")])


class Adding(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: self.assertEqual(os.listdir(PLAIN), [], "a plain file was left"))
        self.addCleanup(lambda: self.assertEqual(sandbox._answers, set()))

    def reviewed(self, pid, files):
        r = sent(pid, files)
        self.assertEqual(r.status_code, 202, r.body)
        self.assertEqual([n for n in os.listdir(PLAIN) if not n.startswith(sandbox.NAMELESS)], [], "gone once it's sealed")   # (being read by now)
        j = ended(pid, r.json()["id"], "preview")
        self.assertEqual(j["state"], "preview", j)
        return j

    def added(self, pid, files):
        j = saved(pid, self.reviewed(pid, files)["id"])
        self.assertEqual(j["state"], "done", j)
        return j

    def nothing_left(self, pid):
        self.assertEqual((os.listdir(PLAIN), held(pid), sealed_files(pid)), ([], [], []))
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/jobs").json(), [])
        with mode.database() as db:
            self.assertEqual(notes(db), [])

    def refused(self, pid, files, status, *words):
        r = sent(pid, files)
        self.assertEqual(r.status_code, status, r.body)
        for w in words:
            self.assertIn(w, r.json()["detail"])
        self.assertNotIn(TMP, r.json()["detail"])
        self.assertNotIn("server", r.json()["detail"])
        self.nothing_left(pid)


class Add(Adding):
    def test_added(self):
        for files, importer, title in (({"MyChart.zip": MYCHART}, "epic-mychart", "MyChart.zip"),
                                       ({"results.pdf": PDF}, "pdf-labs", "results.pdf"),
                                       ([("a.csv", CSV), ("b.csv", CSV_B), ("a.csv", CSV.replace(b"Ferritin", b"Zinc"))], "csv", "a.csv and 2 more")):
            with self.subTest(title):
                pid = new_profile()
                j = self.reviewed(pid, files)
                self.assertEqual((j["importer"], j["title"]), (importer, title), j)
                j = saved(pid, j["id"])
                self.assertEqual((j["state"], j["title"]), ("done", title), j)
                self.assertGreater(sum(j["counts"]["kinds"].values()) if j["counts"].get("kinds") else j["counts"]["results"], 0)
                (entry,) = inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]
                self.assertEqual(entry["id"], j["import_id"])
        self.assertEqual(entry["files"], ["a (2).csv", "a.csv", "b.csv"])

    def test_nothing_left_after_a_refusal(self):
        pid = new_profile()
        for files, status, words in (
                ({"empty.csv": b""}, 400, "is empty"),
                ({"notes.zip": b"this is no zip"}, 400, "isn't a zip file"),
                ({"MyChart half.zip": MYCHART[:4000]}, 400, "“MyChart half.zip” can't be unpacked. It may be incomplete: get it again, then add it. Nothing was saved."),
                ({}, 400, phone_add.NONE_SAID)):
            with self.subTest(list(files)):
                self.refused(pid, files, status, words)
        with given.settings(UPLOAD_MAX_FILE_MB=1, UPLOAD_MAX_TOTAL_MB=2, UPLOAD_MAX_FILES=3):
            big = b"x" * (config.MB + 1)
            self.refused(pid, {"big.csv": big}, 413, "at most 1 MB")
            self.refused(pid, {f"{n}.csv": big[:-1] for n in "abc"}, 413, "at most 2 MB")
            self.refused(pid, {f"{n}.csv": CSV for n in "abcd"}, 413, "at most 3 files")
            self.refused(pid, {"many.zip": zipped({f"{n}.csv": CSV for n in "abcd"})}, 413, "4 files")
            self.refused(pid, {"wide.zip": zipped({"a.csv": big})}, 413, "at most 1 MB")

    def test_a_full_phone(self):
        """No room at each write, one after another: sealing the copies, then what's unpacked."""
        pid, files, n = new_profile(), {"MyChart.zip": MYCHART, "b.csv": CSV}, 0
        write = crypto.StreamWriter.write
        while True:
            n, left = n + 1, [n + 1]

            def full(w, piece):
                left[0] -= 1
                if not left[0]:
                    raise FULL
                return write(w, piece)
            with mock.patch.object(crypto.StreamWriter, "write", full):   # weakened: the real write, but for the one with no room
                r = sent(pid, files)
            if r.status_code == 202:
                break
            self.assertEqual((r.status_code, "enough space on this phone" in r.json()["detail"]), (507, True), r.body)
            self.assertNotIn(TMP, r.json()["detail"])
            self.nothing_left(pid)
        self.assertGreater(n, 5, "both files' copies, and what the zip held")
        self.assertEqual(ended(pid, r.json()["id"], "preview")["state"], "preview")

    def test_a_folder_that_cant_be_taken(self):
        """Its rename fails, with the folder there: what's in it is removed where it stands, and the phone is said to be full."""
        pid, real = new_profile(), os.rename
        for code in (errno.ENOSPC, errno.EIO, errno.EACCES):
            def full(a, b, *more, **k):
                if str(a).endswith("adding"):
                    raise OSError(code, os.strerror(code))
                return real(a, b, *more, **k)
            with self.subTest(code), mock.patch.object(os, "rename", full):   # weakened: the real one, but for this folder's
                r = sent(pid, {"a.csv": CSV, "b.csv": CSV_B})
            self.assertEqual((r.status_code, r.json()["detail"]), (507, phone_add.FULL_SAID), code)
            self.nothing_left(pid)
        self.assertEqual(self.reviewed(pid, {"a.csv": CSV})["title"], "a.csv")

    def test_no_room_said_before_it_starts(self):
        pid = new_profile()
        with mock.patch.object(phone_add, "_free", lambda: 10):   # weakened: a phone with 10 bytes left
            self.refused(pid, {"a.csv": CSV * 100}, 507, f"needs about {uploads._size(len(CSV) * 100)} free, and there's 10 bytes")

    def test_no_room_in_the_database(self):
        """As the upload is made, as it's finished and as its import is queued; even its end can't be written at first."""
        pid, small = new_profile(), sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(small.close)
        small.execute("PRAGMA max_page_count=1")

        def full(*_, **__):
            small.execute("CREATE TABLE t(a)")   # SQLite's own "database or disk is full"
        discard, tries = uploads.discard, []

        def first_full(*a):
            tries.append(1)
            return full() if len(tries) == 1 else discard(*a)
        for module, name in ((uploads, "create"), (dbm, "meta_set"), (uploads, "finish"), (jobs, "submit")):
            tries.clear()
            with (self.subTest(name), mock.patch.object(module, name, full),   # weakened: SQLite's own error, raised where it would be
                  mock.patch.object(uploads, "discard", first_full)):   # weakened: the real one from its second call on
                self.refused(pid, {"a.csv": CSV}, 507, "enough space on this phone")

    def test_gone_whatever_fails_first(self):
        """The plain copies are taken before the profile's number, the person or the database is looked at."""
        pid, leaving = new_profile(), {"a.csv": CSV, "b.csv": CSV_B}
        self.assertEqual(sent("one", leaving).status_code, 422)
        self.assertEqual(os.listdir(PLAIN), [])
        shm = sqlite3.OperationalError("disk I/O error")
        shm.sqlite_errorcode = sqlite3.SQLITE_IOERR_SHMSIZE   # as with no room for the log's index
        broken = sqlite3.OperationalError("disk I/O error")
        broken.sqlite_errorcode = sqlite3.SQLITE_IOERR
        for module, name in ((dbm, "connect"), (phone, "session"), (routes_phone_add, "need")):
            for error, status in ((shm, 507), (FULL, 507), (broken, 500)):
                with self.subTest(name, status=status), mock.patch.object(module, name, side_effect=error):   # weakened: SQLite's own error, raised where it would be
                    r = sent(pid, leaving)
                self.assertEqual(r.status_code, status, r.body)
                if status == 507:
                    self.assertEqual(r.json()["detail"], phone_add.FULL_SAID)
                self.nothing_left(pid)

    def test_what_a_reading_left(self):
        """The empty file a stop leaves between its making and its name's going is cleared at the next start."""
        for name in (sandbox.NAMELESS + "abc", "another-file"):
            open(os.path.join(PLAIN, name), "wb").close()
        phone_add.clear()
        self.assertEqual(os.listdir(PLAIN), ["another-file"])
        os.remove(os.path.join(PLAIN, "another-file"))

    def test_nothing_is_set_aside(self):
        """A document that can't be read leaves nothing once it's dismissed; one beside a file that was read goes with the import's undo."""
        pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"
        for name, raw in (("letter.pdf", pdf), ("card.jpg", picture(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.jpg"))), ("card.png", picture(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png")))):
            with self.subTest(name):
                pid = new_profile()
                j = ended(pid, sent(pid, {name: raw}).json()["id"], "preview")
                self.assertEqual((j["state"], j["aside"], len(held(pid))), ("preview", None, 1), j)   # (it waits to be kept as a document: tests/test_phone_keep.py)
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/discard").status_code, 200)
                self.assertEqual((held(pid), sealed_files(pid)), ([], []))
                j = self.reviewed(pid, {name: raw, "labs.csv": CSV})
                self.assertEqual((j["aside"], len(held(pid))), (None, 1))
                j = saved(pid, j["id"])
                self.assertEqual((j["state"], len(held(pid))), ("done", 1), j)
                self.assertEqual(undone(pid, j["import_id"]).status_code, 200)
                self.assertEqual((held(pid), sealed_files(pid)), ([], []))

    def test_no_room_as_its_read(self):
        """The copy the reader is given doesn't fit: the import ends in words, its upload gone."""
        pid, real = new_profile(), sandbox.nameless

        @contextlib.contextmanager
        def full():
            with real() as (f, fd):
                yield mock.Mock(wraps=f, write=mock.Mock(side_effect=FULL)), fd
        with mock.patch.object(sandbox, "nameless", full):   # weakened: the real file, with no room in it
            r = sent(pid, {"a.csv": CSV})
            j = ended(pid, r.json()["id"], "preview")
        self.assertEqual((j["state"], j["title"]), ("failed", "a.csv"), j)
        self.assertIn("enough space on this phone", j["message"])
        self.assertIn("Nothing was saved", j["message"])
        self.assertEqual((held(pid), sealed_files(pid)), ([], []))

    def test_the_same_file_twice(self):
        pid = new_profile()
        self.added(pid, {"labs.csv": CSV})
        with mode.database() as db:
            before = records.served(db, pid)
        j = self.reviewed(pid, {"labs again.csv": CSV})
        self.assertEqual((j["new"], j["duplicates"]["results"]), (False, 2), j)
        self.assertEqual(pressed(pid, j["id"]).status_code, 409)   # nothing to add: only turned down
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/discard").status_code, 200)
        j = job(pid, j["id"])
        self.assertEqual((j["state"], j["import_id"], "title" in j), ("discarded", None, False), j)
        with mode.database() as db:
            self.assertEqual(records.served(db, pid), before)
        self.assertEqual(len(inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]), 1)
        self.assertEqual(len(held(pid)), 1)

    def test_again_after_a_failure(self):
        pid = new_profile()
        self.refused(pid, {"MyChart.zip": MYCHART[:4000]}, 400)
        self.added(pid, {"MyChart.zip": MYCHART})

    def test_a_review_discarded(self):
        pid = new_profile()
        j = self.reviewed(pid, {"labs.csv": CSV})
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/discard").status_code, 200)
        self.assertEqual((held(pid), sealed_files(pid), job(pid, j["id"]).get("title")), ([], [], None))
        with mode.database() as db:   # nor anywhere in the job's row
            row = rowprint.opened("jobs", dict(db.execute("SELECT * FROM jobs WHERE id=?", (j["id"],)).fetchone()))
        self.assertNotIn("labs.csv", json.dumps(row))

    def test_columns_matched_keep_the_title(self):
        pid = new_profile()
        j = self.reviewed(pid, {"odd.csv": b"When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n"})
        self.assertEqual((list(j["columns"]), j["title"]), (["odd.csv"], "odd.csv"), j)
        at = f"/api/profiles/{pid}/jobs/{j['id']}"
        r = inside("POST", f"{at}/review", {"answers": {f"column:0:{field}": str(i) for i, field in enumerate(("date", "test", "value", "unit"))}})
        self.assertEqual((r.status_code, r.json().get("can_add")), (200, True), r.body)
        self.assertEqual(pressed(pid, j["id"]).status_code, 200)   # read again with them
        j = ended(pid, j["id"], "preview")
        self.assertEqual((j["state"], j["title"], j["counts"]["results"]), ("preview", "odd.csv", 1), j)

    def test_nobody_elses_profile(self):
        self.assertEqual(sent(999999, {"a.csv": CSV}).status_code, 404)
        self.assertEqual(os.listdir(PLAIN), [])

    def test_limits(self):
        self.assertEqual(inside("GET", "/api/uploads/limits").json(), {"file_bytes": 1000 * config.MB, "total_bytes": 2000 * config.MB, "files": 5000})
        self.assertEqual(str(phone_add.uploads.too_big(True)), "A file can be at most 1000 MB.")


class Taken(Adding):
    """What's taken from disk, and what a name can do."""

    def asked(self, pid, body):
        return inside("POST", f"/api/profiles/{pid}/phone/add", body)

    def test_only_plain_files_left_for_it(self):
        pid, secret = new_profile(), os.path.join(TMP, "secret.csv")
        with open(secret, "wb") as f:
            f.write(CSV)
        for name, make in (("a link", lambda p: os.symlink(secret, p)), ("a folder", os.mkdir), ("a pipe", os.mkfifo)):
            with self.subTest(name):
                os.makedirs(ADDING)
                make(os.path.join(ADDING, "0"))
                r = self.asked(pid, {"names": ["a.csv"]})
                self.assertEqual((r.status_code, r.json()["detail"]), (400, phone_add.UNREAD_SAID))
                self.nothing_left(pid)
        elsewhere = os.path.join(TMP, "elsewhere")
        os.mkdir(elsewhere)
        shutil.copy(secret, os.path.join(elsewhere, "0"))
        os.symlink(elsewhere, ADDING)
        self.assertEqual(self.asked(pid, {"names": ["a.csv"]}).status_code, 400)
        self.nothing_left(pid)
        self.assertEqual((os.listdir(elsewhere), os.path.getsize(secret)), (["0"], len(CSV)), "what a link names is left alone")

    def test_a_link_put_in_its_place_meanwhile(self):
        pid, secret, real = new_profile(), os.path.join(TMP, "secret-2.csv"), phone_add._open
        with open(secret, "wb") as f:
            f.write(CSV)

        def swapped(at, n):
            os.unlink(str(n), dir_fd=at)
            os.symlink(secret, str(n), dir_fd=at)
            return real(at, n)
        with mock.patch.object(phone_add, "_open", swapped):   # weakened: the real one, the file changed just before
            self.refused(pid, {"a.csv": CSV}, 400, phone_add.UNREAD_SAID)

    def test_never_more_than_named_nor_fewer(self):
        pid = new_profile()
        leave([CSV, CSV_B])
        r = self.asked(pid, {"names": ["a.csv"]})
        j = ended(pid, r.json()["id"], "preview")
        self.assertEqual((j["counts"]["results"], uploads_of(pid, j)), (2, ["a.csv"]))
        other = new_profile()
        leave([CSV])
        self.assertEqual(self.asked(other, {"names": ["a.csv", "b.csv"]}).status_code, 400)
        self.nothing_left(other)

    def test_a_body_that_isnt_one(self):
        pid = new_profile()
        for body in (None, [], "a.csv", {}, {"names": "a.csv"}, {"names": [1]}, {"names": [["a.csv"]]}, {"names": []}, {"names": {"0": "a"}}):
            with self.subTest(body=body):
                leave([CSV])
                r = self.asked(pid, body)
                self.assertEqual((r.status_code, r.json()["detail"]), (400, phone_add.NONE_SAID))
                self.nothing_left(pid)
        with self.subTest("nothing left there"):
            self.assertEqual(self.asked(pid, {"names": ["a.csv"]}).json()["detail"], phone_add.UNREAD_SAID)

    def test_names(self):
        pid = new_profile()
        for name, kept in (("../../etc/labs.csv", "_.._etc_labs.csv"), ("a\\b/labs.csv", "a_b_labs.csv"), ("la\x00bs\n\u202e.csv", "la bs.csv"),
                           ("C:labs.csv", "C_labs.csv"), ("x" * 300 + ".csv", "x" * 196 + ".csv"), (" .csv", "File.csv"),
                           ("\u00e9" * 300 + ".csv", "\u00e9" * 98 + ".csv"), ("bad\ud800.csv", "bad\ufffd.csv")):
            with self.subTest(name=name[:20]):
                j = self.reviewed(pid, {name: CSV})
                self.assertEqual((j["title"], uploads_of(pid, j)), (kept, [kept]))
                inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/discard")

    def test_clean_and_apart(self):
        for name in ("", " ", ".", "..", "...", "/", "\n", "\u202e"):
            self.assertRegex(phone_add.clean(name), r"^(File|_)$")
        for name in (".zip", "...zip", "a" + "." * 300, "a." + "b" * 300, "\U0001f600" * 200, "a..zip", "~", "CON"):
            self.assertEqual(uploads.clean_path(phone_add.clean(name)), phone_add.clean(name))
            self.assertLessEqual(len(phone_add.clean(name).encode()), phone_add.NAME_BYTES)
        self.assertEqual(phone_add.apart(["a.pdf", "A.pdf", "a.pdf", "a (2).pdf", "b.zip", "b", "b.zip"]),
                         ["a.pdf", "A (2).pdf", "a (3).pdf", "a (2) (2).pdf", "b.zip", "b (2)", "b (3).zip"])
        many = phone_add.apart(["a.zip"] * 5000)
        self.assertIsNone(uploads._conflict(many))

    def test_two_zips_of_one_name(self):
        pid = new_profile()
        j = self.reviewed(pid, [("labs.zip", zipped({"a.csv": CSV})), ("labs.zip", zipped({"a.csv": CSV_B}))])
        self.assertEqual((j["counts"]["results"], uploads_of(pid, j)), (3, ["labs (2)/a.csv", "labs/a.csv"]))


def uploads_of(pid, j):
    with mode.database() as db:
        return sorted(uploads.manifest(db, pid, j["upload_id"]))


class Gate:
    """The thread reader, each job held until it's let go; most: how many were ever read at once."""
    def __init__(self):
        self.started, self.go, self.now, self.most = threading.Semaphore(0), threading.Event(), 0, 0

    def __call__(self, job_fd, files_fd):
        jobs_fd, person_fd = os.dup(job_fd), os.dup(files_fd)
        r, w = os.pipe()
        over = threading.Event()
        self.now += 1
        self.most = max(self.most, self.now)

        def talk():
            os.write(w, reader.HEAD.pack(1, reader.UP))
            while not (self.go.wait(0.01) or over.is_set()):
                pass
            if over.is_set():
                os.close(w)
            else:
                pipe, _ = reader.in_thread(jobs_fd, person_fd)
                os.read(pipe, reader.HEAD.size)   # its own "up"
                with contextlib.suppress(BrokenPipeError):
                    while piece := os.read(pipe, 1 << 16):
                        os.write(w, piece)
                os.close(pipe)
                os.close(w)
            os.close(jobs_fd)
            os.close(person_fd)
        t = threading.Thread(target=talk, daemon=True)
        t.start()
        self.started.release()

        def stop():
            over.set()
            t.join(10)
            self.now -= 1
        return r, stop


class Reading(Adding):
    def stop(self, **name):
        r = inside("POST", "/api/phone/reading/stop", name)
        self.assertEqual(r.status_code, 200, r.body)
        return r.json()

    def gate(self):
        g = Gate()
        p = mock.patch.object(sandbox, "reader", g)   # weakened: the phone app's to set; the thread reader, held
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(g.go.set)
        return g

    def test_stopped(self):
        self.assertEqual((self.stop(job=10**6), self.stop(once="none")), ({"stopped": False},) * 2)
        pid, g = new_profile(), self.gate()
        jid = sent(pid, {"labs.csv": CSV}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        self.assertEqual((self.stop(job=jid + 1), self.stop(once="k")), ({"stopped": False},) * 2)
        self.assertEqual(self.stop(job=jid), {"stopped": True})
        j = ended(pid, jid)
        self.assertEqual((j["state"], j["message"], j["title"]), ("failed", "You stopped it. Nothing was saved.", "labs.csv"))
        self.assertEqual((held(pid), sealed_files(pid)), ([], []))
        self.assertEqual(self.stop(job=jid), {"stopped": False}, "it's over")
        jid = sent(pid, {"letter.pdf": PDF}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        self.stop(job=jid)
        self.assertEqual((ended(pid, jid)["state"], held(pid), sealed_files(pid)), ("failed", [], []), "a document neither")
        g.go.set()
        self.added(pid, {"labs.csv": CSV})

    def test_stopped_while_unpacking(self):
        pid, g, out = new_profile(), self.gate(), []
        t = threading.Thread(target=lambda: out.append(sent(pid, {"MyChart.zip": MYCHART}, "the zip")))
        t.start()
        self.assertTrue(g.started.acquire(timeout=20))
        self.assertEqual(self.stop(once="another"), {"stopped": False})
        self.assertEqual(self.stop(once="the zip"), {"stopped": True})
        t.join(20)
        self.assertEqual((out[0].status_code, out[0].json()["detail"]), (409, "You stopped it."))
        self.nothing_left(pid)

    def three(self):
        """An import being read, one in the queue and one whose zip waits to be unpacked: (profile, gate, the two jobs, the
        thread that adds the third, its answers)."""
        pid, g, out = new_profile(), self.gate(), []
        first = sent(pid, {"labs.csv": CSV}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        second = sent(pid, {"more.csv": CSV_B}).json()["id"]
        t = threading.Thread(target=lambda: out.append(sent(pid, {"MyChart.zip": MYCHART}, "the zip")))
        t.start()
        end = time.monotonic() + 20
        while len(sandbox._answers) < 2:
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        return pid, g, first, second, t, out

    def test_each_stopped_by_its_name(self):
        """Whichever is stopped, being read or waiting, the other two go on."""
        for which in ("read", "queued", "adding"):
            with self.subTest(which):
                pid, g, first, second, t, out = self.three()
                name = {"read": {"job": first}, "queued": {"job": second}, "adding": {"once": "the zip"}}[which]
                self.assertEqual(self.stop(**name), {"stopped": True})
                if which == "queued":   # at once: its turn needn't come
                    j = job(pid, second)
                    self.assertEqual((j["state"], j["message"], "title" in j), ("discarded", "You stopped it. Nothing was saved.", False))   # (no name kept, as of one turned down)
                    self.assertEqual(self.stop(**name), {"stopped": False})
                g.go.set()
                t.join(60)
                self.assertEqual(out[0].status_code, 409 if which == "adding" else 202, out[0].body)
                if which == "adding":
                    self.assertEqual(out[0].json(), {"detail": "You stopped it."})
                if which == "read":
                    self.assertEqual(ended(pid, first)["state"], "failed")
                left = [x for x, w in ((first, "read"), (second, "queued"), (out[0].json().get("id"), "adding")) if w != which]
                self.assertEqual([ended(pid, x, "preview")["state"] for x in left], ["preview"] * 2)
                self.assertEqual(len(held(pid)), 2)

    def test_stopped_as_its_adding_ends(self):
        """Between two readings, or once its import is queued: it's still the one that was named, and ends."""
        pid, add = new_profile(), phone_add.add

        def late(*args):
            jid = add(*args)
            ended(pid, jid, "preview")
            self.assertEqual(self.stop(once="k"), {"stopped": True})
            return jid
        with mock.patch.object(phone_add, "add", late):   # weakened: the same, with a stop just before its answer
            r = sent(pid, {"labs.csv": CSV}, "k")
        self.assertEqual((r.status_code, r.json()), (409, {"detail": "You stopped it."}))
        self.assertEqual((held(pid), sealed_files(pid)), ([], []))
        self.assertEqual([j["state"] for j in inside("GET", f"/api/profiles/{pid}/jobs").json()], ["discarded"])

    def test_a_stopped_add_is_always_answered_alike(self):
        """Also as an Apple Health export is written again without what isn't kept."""
        pid, g, out = new_profile(), self.gate(), []
        health = b'<?xml version="1.0"?>\n<!DOCTYPE HealthData>\n<HealthData locale="en_US">\n</HealthData>\n'
        t = threading.Thread(target=lambda: out.append(sent(pid, {"export.xml": health}, "k")))
        t.start()
        self.assertTrue(g.started.acquire(timeout=20))
        self.assertEqual(self.stop(once="k"), {"stopped": True})
        t.join(20)
        self.assertEqual((out[0].status_code, out[0].json()), (409, {"detail": "You stopped it."}))
        self.nothing_left(pid)

    def test_stopped_as_its_only_me_items_are_read(self):
        """The last of an export's readings: its reader ends too, and the turn is another's."""
        pid, shown, reading = new_profile(), jobs._own_shown, threading.Event()
        files = {"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps({
            "events": [{"id": 1, "t": "2025-04-01T10:00:00", "k": "visit", "title": "A visit"}], "details": {}, "labs": [], "costs": []}).encode(),
                 export.ONLY_ME: json.dumps([{"appt_ident": None, "items": [{"kind": "question", "text": "Is it a fictional question?"}]}]).encode()}
        g = Gate()

        def slow(*args):
            sandbox.reader = g   # (this reading alone is held)
            reading.set()
            return shown(*args)
        self.addCleanup(setattr, sandbox, "reader", sandbox.reader)
        self.addCleanup(g.go.set)
        with mock.patch.object(jobs, "_own_shown", slow):   # weakened: the same, its reader held
            jid = sent(pid, {"export.zip": zipped(files)}).json()["id"]
            self.assertTrue(reading.wait(20))
            self.assertTrue(g.started.acquire(timeout=20))
            self.assertEqual(self.stop(job=jid), {"stopped": True})
            j = ended(pid, jid)
        self.assertEqual((j["state"], j["message"]), ("failed", "You stopped it. Nothing was saved."))
        end = time.monotonic() + 10
        while sandbox._reading is not None:
            self.assertLess(time.monotonic(), end, "its reader goes on")
            time.sleep(0.01)
        self.assertEqual((g.now, held(pid)), (0, []))

    def test_stopped_between_its_readings(self):
        pid, plans, stops = new_profile(), jobs._plans, []
        run, over = jobs.run, threading.Event()   # over: the job's own thread is through, and has the stop's answer; its state says it's over before that

        def late(db, at, *args, **kw):
            stops.append(self.stop(job=jobs.recent(db, at)[0]["id"]))
            return plans(db, at, *args, **kw)

        def through(jid):
            try:
                run(jid)
            finally:
                over.set()
        with mock.patch.object(jobs, "run", through), mock.patch.object(jobs, "_plans", late):   # weakened: the same, with a stop once the file has been read
            jid = sent(pid, {"labs.csv": CSV}).json()["id"]
            self.assertTrue(over.wait(60))
            j = job(pid, jid)
        self.assertEqual((stops, j["state"], j["message"]), ([{"stopped": True}], "discarded", "You stopped it. Nothing was saved."))
        self.assertEqual((held(pid), sealed_files(pid)), ([], []))

    def test_one_thats_read_or_being_saved_isnt_stopped(self):
        pid = new_profile()
        jid = self.reviewed(pid, {"labs.csv": CSV})["id"]
        self.assertEqual(self.stop(job=jid), {"stopped": False})
        for state in ("queued", "running"):   # as while it's saved, which its review was asked for
            with mode.database() as db:
                db.execute("UPDATE jobs SET state=?, stage='saving' WHERE id=?", (state, jid))
                self.assertEqual(self.stop(job=jid), {"stopped": False})
                db.execute("UPDATE jobs SET state='preview', stage=NULL WHERE id=?", (jid,))
        self.assertEqual(saved(pid, jid)["state"], "done")

    def test_a_stop_that_names_nothing(self):
        for body in ({}, None, [], "x", {"job": "1"}, {"job": True}, {"job": 0}, {"job": -1}, {"job": 1.5}, {"job": 2**63}, {"job": None}, {"once": ""}, {"once": 5},
                     {"once": "k" * 101}, {"job": 1, "once": "k"}, {"job": 1, "more": 1}, {"other": 1}):
            r = inside("POST", "/api/phone/reading/stop", body)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": "Say which one to stop."}), body)

    def test_only_who_may_add_stops_it(self):
        pid, g = new_profile(), self.gate()
        jid = sent(pid, {"labs.csv": CSV}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        with mode.database() as db:
            who = db.execute("SELECT user_id, role FROM memberships WHERE profile_id=?", (pid,)).fetchone()
            for role, status in (("viewer", 403), (None, 409), (None, 404)):   # (409: someone's access names it, so its row was lost)
                if status == 404:
                    db.execute("DELETE FROM memberships WHERE profile_id=?", (pid,))
                with mock.patch.object(main, "role_of", return_value=role):   # weakened: a role nobody on a phone has, as every profile is the person's
                    r = inside("POST", "/api/phone/reading/stop", {"job": jid})
                self.assertEqual((r.status_code, r.json().get("damaged")), (status, True if status == 409 else None))
            db.execute("INSERT INTO memberships(profile_id, user_id, role) VALUES(?, ?, ?)", (pid, *who))
        g.go.set()
        self.assertEqual(ended(pid, jid, "preview")["state"], "preview")

    def test_one_at_a_time(self):
        """A second file waits its turn, in the queue or to be unpacked, and both are read."""
        pid, g, out = new_profile(), self.gate(), []
        first = sent(pid, {"labs.csv": CSV}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        second = sent(pid, {"more.csv": CSV_B}).json()["id"]
        t = threading.Thread(target=lambda: out.append(sent(pid, {"MyChart.zip": MYCHART})))
        t.start()
        self.assertFalse(g.started.acquire(timeout=0.5))
        self.assertEqual((job(pid, first)["state"], job(pid, second)["state"]), ("running", "queued"))
        g.go.set()
        t.join(60)
        for jid in (first, second, out[0].json()["id"]):
            self.assertEqual(ended(pid, jid, "preview")["state"], "preview")
        self.assertEqual(g.most, 1)


# ------------------------------------------------------------------ stopped at any moment

def app(tmp, body):
    """body run inside the app's own start and end, in a process of its own on data folder tmp: what it prints as JSON last,
    or None if it was ended."""
    script = f"""
import asyncio, json, os, sys, time
sys.path.insert(0, {ROOT!r})
from server import config, crypto, jobs, main, phone_add, reader, records, route_policy as rp, sandbox, uploads
crypto.keyring.hand_over([{mode.KEY!r}])
sandbox.reader = reader.in_thread
{inspect.getsource(mode.Answer)}
{inspect.getsource(mode.Inside)}
inside = Inside(main.app)
def ended(*_, **__):
    os._exit(9)
async def go():
    async with main.lifespan(main.app):
        print(json.dumps(await asyncio.to_thread(body)))
def add(pid, name):
    os.makedirs({os.path.join(tmp, "temporary", "adding")!r})
    with open({os.path.join(tmp, "temporary", "adding", "0")!r}, "wb") as f:
        f.write(open({os.path.join(tmp, "picked")!r}, "rb").read())
    return inside("POST", f"/api/profiles/{{pid}}/phone/add", {{"names": [name]}}).json()["id"]
def until(pid, jid, *states):
    while (j := inside("GET", f"/api/profiles/{{pid}}/jobs/{{jid}}").json())["state"] not in (*states, "done", "failed", "discarded"):
        time.sleep(0.02)
    return j
def body():
{body}
asyncio.run(go())
"""
    env = {**os.environ, **mode.data_env(tmp), "TMPDIR": os.path.join(tmp, "temporary")}
    r = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    if r.returncode == 9:
        return None
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout.strip().splitlines()[-1])


NEXT = """    return {"jobs": inside("GET", "/api/profiles/1/jobs").json(), "records": len(inside("GET", "/api/profiles/1/imports").json()["imports"])}"""


class Stopped(unittest.TestCase):
    def ended_at(self, point):
        """A profile made, MyChart.zip added and the process ended at point; then what's on disk."""
        tmp = mode.in_folder("sanguity-phone-add-stop-")
        self.addCleanup(shutil.rmtree, tmp, True)
        plain = os.path.join(tmp, "temporary")
        os.makedirs(plain)
        with open(os.path.join(tmp, "picked"), "wb") as f:
            f.write(MYCHART)
        got = app(tmp, f"""    pid = inside("POST", "/api/profiles", {{"name": "Rosalind Fictional"}}).json()["id"]
{point}
    jid = add(pid, "MyChart.zip")
    until(pid, jid, "preview")
    at = f"/api/profiles/{{pid}}/jobs/{{jid}}"
    inside("POST", at + "/add", {{"mark": inside("GET", at + "/review").json()["mark"]}})
    return until(pid, jid)""")
        self.assertIsNone(got, "the process wasn't ended where it was meant to be")
        return tmp, plain

    def on_disk(self, tmp):
        up = os.path.join(tmp, "profiles", "1", "uploads")
        return ([r[0] for r in mode.rows(tmp, "SELECT state FROM uploads WHERE state != 'discarded'")],
                [n for _, _, names in os.walk(up) for n in names])

    def test_a_stop_while_reading(self):
        for name, point, plain_left, job_left in (
                ("taken", "    phone_add.add = ended", True, False),
                ("the copy", "    crypto.StreamWriter.write = ended", True, False),
                ("before it's unpacked", "    uploads.finish = ended", False, False),
                ("unpacking", "    whole = uploads._Arriving.whole\n    uploads._Arriving.whole = lambda a: ended() if a.n == 2 else whole(a)", False, False),
                ("before it's queued", "    jobs.submit = ended", False, False),
                ("reading", "    real = reader.in_thread\n    n = []\n    def second(*a):\n        n.append(1)\n"
                            "        return real(*a) if len(n) == 1 else ended()\n    sandbox.reader = second", False, True)):
            with self.subTest(name):
                tmp, plain = self.ended_at(point)
                self.assertEqual(bool(os.listdir(plain)), plain_left)
                if name != "taken":
                    self.assertNotEqual(self.on_disk(tmp), ([], []), "something was left to clear")
                now = app(tmp, NEXT)
                self.assertEqual((os.listdir(plain), self.on_disk(tmp), now["records"]), ([], ([], []), 0))
                self.assertEqual([(j["state"], j["title"], j["message"]) for j in now["jobs"]],
                                 [("failed", "MyChart.zip", jobs.INTERRUPTED)] if job_left else [])

    def test_a_stop_while_saving(self):
        tmp, plain = self.ended_at("    from server import labmap\n    labmap.remember = ended")   # (called by the save alone, its records written)
        now = app(tmp, NEXT)
        self.assertEqual([(j["state"], j["title"]) for j in now["jobs"]], [("preview", "MyChart.zip")])
        self.assertEqual((os.listdir(plain), now["records"], self.on_disk(tmp)[0]), ([], 0, ["ready"]))

    def test_plain_copies_go_though_the_start_stops(self):
        tmp, plain = self.ended_at("    crypto.StreamWriter.write = ended")
        self.assertNotEqual(os.listdir(plain), [])
        r = mode.start_app(tmp, {"TMPDIR": plain}, key=b"z" * 32)   # another key than the records'
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(plain), [])


class Sweep(Adding):
    def test_only_what_an_adding_left(self):
        """What a start clears is that upload alone, and never one in use, whatever its note says."""
        pid = new_profile()
        kept, waiting = self.added(pid, {"MyChart.zip": MYCHART})["upload_id"], self.reviewed(pid, {"labs.csv": CSV_B})["upload_id"]
        with mode.database() as db:
            self.assertEqual(notes(db), [], "none once the import is queued")
            left, other = [uploads.create(db, pid, mode.person_id()) for _ in range(2)]
            for up in (left, other):
                uploads.add_file(db, pid, up, "a.txt", io.BytesIO(b"fictional"))
            for k, v in ((left, pid), (kept, pid), (waiting, pid), (10**15, pid), ("x", pid), (other, "x")):
                dbm.meta_set(db, f"{phone_add.ADDING}{k}", str(v))
            for k, v in ((10**30, pid), (5, 10**30), (6, None), ("", ""), ("7'", "\u00b2")):   # as only a backup made by hand has
                db.execute("INSERT INTO meta(k, v) VALUES(?, ?)", (f"{phone_add.ADDING}{k}", None if v is None else str(v)))
            uploads.cleanup(db)
            self.assertEqual((sorted(u for u, _ in held(pid)), notes(db)), (sorted([kept, waiting, other]), []))


def notes(db):
    return [r[0] for r in db.execute("SELECT k FROM meta WHERE k LIKE 'phone_adding:%'")]


# ------------------------------------------------------------------ undo

T = "2025-04-01T09:00:00"
FILE = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional file",
        "events": [{"id": 1, "t": T, "k": "visit", "title": "Annual physical (fictional)", "sub": "", "key": "f:v1"},
                   {"id": 2, "t": "2025-04-11T09:00:00", "k": "visit", "title": "Follow-up (fictional)", "sub": "", "key": "f:v2"},
                   {"id": 3, "t": "2025-04-11T09:05:00", "k": "visit", "title": "Clinic visit (fictional)", "sub": "", "key": "f:v3"},
                   {"id": 4, "t": "2025-04-20", "k": "med", "title": "Fictionamide 10 mg tablet", "sub": "", "key": "f:m1"}],
        "details": {}, "costs": [],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "loinc": "718-7", "key": "f:hgb", "panel": "CBC", "pts": [[T, 13.5, 12, 16, "", "13.5"]]},
                 {"name": "HGB-X", "unit": "g/dL", "key": "f:hgbx", "panel": "CBC", "pts": [["2025-05-01T09:00:00", 13.1, 12, 16, "", "13.1"]]}]}


def was(n):
    e = FILE["events"][n]
    return {"t": e["t"], "k": e["k"], "title": e["title"]}


EXTRA = {"id": 9, "t": "2025-07-01T09:00:00", "k": "visit", "title": "New visit (fictional)", "sub": "", "key": "f:v9"}
CORRECTIONS = {
    "edits": [{"action": "hide", "key": "f:v1", "value": {"was": was(0)}, "at": 1700000000, "by": "robin"},
              {"action": "rename", "key": "f:v2", "value": {"was": was(1), "title": "Not a follow-up"}},
              {"action": "date", "key": "f:v3", "value": {"was": was(2), "t": "2020-01-01T09:00:00"}},
              {"action": "rename", "key": "f:m1", "value": {"was": was(3), "title": "Otheramide 5 mg tablet"}}],
    "same": [{"a": "f:one", "b": "f:two", "same": False, "value": {}}],
    "marks": [{"key": "pay:h:fictional", "value": {"hsa": "HSA"}}],
    "look": [{"kind": "date_ok", "of": "event", "key": "f:v2", "value": {"batch": "ab12", "title": "Follow-up", "t": "2025-04-11", "why": None,
                                                                       "label": None, "n": 1}}],
    "labmaps": [{"importer": "csv", "name": "HGB-Y", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True}],
    "refiled": [{"key": "f:hgbx", "name": "HGB-X", "unit": "g/dL", "as": "Hemoglobin"}],
    "columns": [{"headers": ["Day", "Name", "Number"], "columns": {"0": "date", "1": "test", "2": "value"}}],
    "units": [{"test": "HGB-X", "unit": "g/dL", "loinc": None, "choice": "apart", "to_unit": "g/L"}]}


# the corrections, decisions and marks an import can bring, each with the columns a profile has one row of
MARKS = {"edits": "", "same_results": "pair", "cost_marks": "target", "look_marks": "target", "labmaps": "lookup", "csv_maps": "lookup",
         "unit_choices": "lookup", "labmap_changes": ""}


def state(pid):
    """Everything an undo is to put back: the records as served, the marks' rows as they open, the documents, the files."""
    with mode.database() as db:
        marks = {t: {i: {k: v for k, v in rowprint.opened(t, r).items() if k != "used"} for i, r in rows.items()}
                 for t, rows in phone_undo.rows(db, pid).items() if t in MARKS}
        docs = [rowprint.opened("documents", dict(r)) for r in db.execute("SELECT * FROM documents WHERE profile_id=? ORDER BY id", (pid,))]
        return {"records": json.loads(records.served(db, pid)), "marks": marks, "documents": docs, "files": sorted(sealed_files(pid))}


def rows_of(pid, table):
    with mode.database() as db:
        return phone_undo.rows(db, pid)[table]


class Undo(Adding):
    maxDiff = 4000

    def there_before(self):
        """A profile with FILE's records, and a correction, a decision and a mark of the person's own."""
        pid = new_profile()
        self.added(pid, {"data.json": json.dumps(FILE).encode()})
        with mode.database() as db, dbm.transaction(db):
            ids = {phone_undo.records._dec(r["body"])["key"]: r["id"] for r in db.execute("SELECT id, body FROM events WHERE profile_id=?", (pid,))}
            edits.add(db, pid, mode.person_id(), "rename", ids["f:v2"], title="My own title")
            crossmatch.decide(db, pid, mode.person_id(), "f:three", "f:four", True, [])
        return pid, ids

    def undo(self, pid, j):
        r = undone(pid, j["import_id"])
        self.assertEqual(r.status_code, 200, r.body)

    def test_undo_takes_it_all_back(self):
        pid, _ = self.there_before()
        before = state(pid)
        for name, more in (("with a new record", [EXTRA]), ("with corrections alone", [])):
            with self.subTest(name):
                data = {**FILE, "events": FILE["events"] + more, "corrections": CORRECTIONS}
                j = self.added(pid, {"export.zip": zipped({"data.json": json.dumps(data)})})
                self.assertIsNotNone(j["import_id"], "something to undo")
                self.assertGreaterEqual(j["restored"]["corrections"], 9)
                now = state(pid)
                titles = {e["title"] for e in now["records"]["events"]}
                self.assertNotIn("Annual physical (fictional)", titles)
                self.assertTrue({"My own title", "Otheramide 5 mg tablet"} <= titles, "the person's own title was left")
                for t in MARKS:
                    self.assertGreater(len(now["marks"][t]), len(before["marks"][t]), t)
                self.undo(pid, j)
                self.assertEqual(state(pid), before)

    def test_records_documents_and_files(self):
        pid, _ = self.there_before()
        before = state(pid)
        j = self.added(pid, {"MyChart.zip": MYCHART})
        self.assertGreater(len(state(pid)["files"]), len(before["files"]))
        self.undo(pid, j)
        self.assertEqual(state(pid), before)

    def test_what_the_person_did_since_stays(self):
        pid, ids = self.there_before()
        j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
        with mode.database() as db, dbm.transaction(db):
            edits.add(db, pid, mode.person_id(), "date", ids["f:v3"], t="2021-02-03")
            crossmatch.decide(db, pid, mode.person_id(), "f:one", "f:two", True, [])
            unitchoices.write(db, pid, None, "HGB-X", None, "g/dL", "alias", "g/L")   # changed in place
        self.undo(pid, j)
        now = state(pid)["marks"]
        self.assertEqual(sorted((x["action"], x["target_key"]) for x in now["edits"].values()), [("date", "f:v3"), ("rename", "f:v2")])
        self.assertEqual(sorted((x["a_key"], x["same"]) for x in now["same_results"].values()), [("f:one", 1), ("f:three", 1)])
        self.assertEqual([json.loads(x["value"])["choice"] for x in now["unit_choices"].values()], ["alias"])
        self.assertEqual([now[t] for t in ("cost_marks", "look_marks", "labmaps", "csv_maps", "labmap_changes")], [{}] * 5)

    def test_what_hangs_on_a_renamed_medication_follows_it_back(self):
        pid, _ = self.there_before()
        j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
        with mode.database() as db:
            me = db.execute("SELECT * FROM users").fetchone()
            with dbm.transaction(db):   # one of the name it brought
                rid = med_reminders.add(db, pid, me, {"med": "otheramide", "name": "Otheramide", "times": ["08:00"], "days": [], "tz": "UTC"})
            self.undo(pid, j)
            self.assertEqual(med_reminders.get(db, pid, rid)["med"], "fictionamide")

    def test_what_was_kept_by_that_name_before_stays(self):
        """Reminders, doses and side effects of a medication the import gave another's name to, kept by that name before it."""
        pid, _ = self.there_before()
        with mode.database() as db:
            me = db.execute("SELECT * FROM users").fetchone()

            def kept(name):
                with dbm.transaction(db):
                    rid = med_reminders.add(db, pid, me, {"med": name.lower(), "name": name, "times": ["08:00"], "days": [], "tz": "UTC"})
                    more = [db.execute(f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'robin', 1700000000)",
                                       (pid, records._enc(b))).lastrowid
                            for t, b in (("med_doses", {"med": name.lower(), "name": name, "t": "2025-05-01T08:00", "status": "taken"}),
                                         ("journal", {"kind": "side_effect", "t": "2025-05-01T09:00", "title": "Fictional rash", "med": name}))]
                return dict(zip(("med_reminders", "med_doses", "journal"), (rid, *more)))

            def of(ids):
                return [records._dec(db.execute(f"SELECT body FROM {t} WHERE id=?", (i,)).fetchone()[0])["med"].lower().split()[0] for t, i in ids.items()]
            theirs, other = kept("Fictionamide"), kept("Otheramide")
            j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
            since = kept("Otheramide")
            self.undo(pid, j)
            self.assertEqual((of(theirs), of(other), of(since)), (["fictionamide"] * 3, ["otheramide"] * 3, ["fictionamide"] * 3))

    def test_a_decision_changed_at_the_review_is_put_back(self):
        """Not the same, said once; the import undone and added again, where the same two are said to be the same; undone."""
        pid, _ = self.there_before()
        file = {"events": [], "details": {}, "costs": [], "labs": [{"name": "Hemoglobin", "unit": "g/L", "loinc": "718-7", "key": "p:hgb",
                                                                   "panel": "CBC", "pts": [[T, 135, 120, 160, "", "135"]]}]}
        raw = {"data.json": json.dumps(file).encode()}
        j = self.reviewed(pid, raw)
        (match,) = j["possible"]
        with mode.database() as db, dbm.transaction(db):
            held = json.loads(crypto.read_file(jobs.preview_path(pid, j["id"])))["data"]["labs"][0]
            ka = crossmatch.point_key(FILE["labs"][0], FILE["labs"][0]["pts"][0])
            kb = crossmatch.point_key(held, held["pts"][0])
            crossmatch.decide(db, pid, mode.person_id(), ka, kb, False, [])
        before = state(pid)["marks"]["same_results"]
        with mode.database() as db:   # (the engine's own: the phone app links two results on their record, not here)
            jobs.confirm(db, pid, j["id"], mode.person_id(), same=[match["ref"]])
        j = ended(pid, j["id"])
        self.assertEqual((j["state"], j["linked"]), ("done", 1), j)
        now = state(pid)["marks"]["same_results"]
        self.assertEqual(sorted(x["same"] for x in now.values()), [1, 1], "the decision was changed")
        self.undo(pid, j)
        self.assertEqual(state(pid)["marks"]["same_results"], before)

    def test_choices_made_at_the_review_before(self):
        """A unit choice, columns and a lab name match of the person's, each changed by an import's review and put back."""
        pid, _ = self.there_before()
        headers, one, two = ["Day", "Name", "Number"], {0: "date", 1: "test", 2: "value"}, {0: "date", 2: "test", 1: "value"}
        with mode.database() as db:
            me = db.execute("SELECT * FROM users").fetchone()

            def review(choice, columns, target, iid):
                unitchoices.write(db, pid, me, "HGB-X", None, "g/dL", choice, "g/L", import_id=iid)
                csvmap.remember(db, pid, me, headers, columns, iid)
                phone_undo.labmap.keep_review(db, pid, "csv", {"labs": [{"name": "HGB-Z", "unit": "g/dL"}]}, {"s:0": target}, me, import_id=iid)
            with dbm.transaction(db):
                review("apart", one, "Hemoglobin", None)
                db.execute("UPDATE labmaps SET checked=NULL WHERE profile_id=?", (pid,))   # one still to check, which a review replaces
            before = state(pid)
            with dbm.transaction(db):
                rows = phone_undo.before(db, pid)
                iid = records.store(db, pid, {"events": [EXTRA], "details": {}, "labs": [], "costs": []}, "upload", fmt="csv")
                review("alias", two, "HGB-X", iid)
                phone_undo.keep(db, pid, iid, rows)
            self.assertNotEqual(state(pid)["marks"], before["marks"])
            note = db.execute("SELECT note FROM imports WHERE id=?", (iid,)).fetchone()[0]
            self.assertTrue(note.startswith(crypto.FIELD), "sealed")
            self.assertIn(("imports", "id", "note"), atrest.FIELDS)
            history.undo(db, pid, iid, me)
            self.assertIsNone(db.execute("SELECT note FROM imports WHERE id=?", (iid,)).fetchone(), "gone with the import")
        self.assertEqual(state(pid), before)

    def test_a_brought_row_changed_or_gone_whatever_its_id(self):
        """In each table: a row it brought goes, under another id too where a profile has one of a kind; one the person changed
        stays, and so does one of theirs that got the id of one they removed."""
        for t in MARKS:
            for how in ("as it was, its id another", "changed", "removed, its id another's"):
                with self.subTest(t, how=how):
                    pid, _ = self.there_before()
                    j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
                    with mode.database() as db, dbm.transaction(db):
                        row = dict(db.execute(f"SELECT * FROM {t} WHERE profile_id=? ORDER BY id DESC LIMIT 1", (pid,)).fetchone())
                        i = row["id"]
                        to = i + 1000 if MARKS[t] else i
                        if how.startswith("as it was"):
                            db.execute(f"UPDATE {t} SET id=?, created_by=NULL WHERE id=?", (to, i))
                        else:
                            col = {"labmaps": "target", "csv_maps": "mapping"}.get(t, "value")
                            v = crypto.dec(row[col])
                            row[col] = crypto.enc("Fictional test" if col == "target" else json.dumps({**json.loads(v), "by": "someone since"}))
                            if how.startswith("removed") and (one := MARKS[t] or ("target" if "target" in row else None)):
                                row[one] = os.urandom(16).hex()
                            db.execute(f"DELETE FROM {t} WHERE id=?", (i,))
                            db.execute(f"INSERT INTO {t}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
                    self.undo(pid, j)
                    left = [dict(r) for r in rows_of(pid, t).values()]
                    if how.startswith("as it was"):
                        self.assertNotIn(to, [r["id"] for r in left])
                    else:
                        self.assertIn(row, left, "the person's")

    def test_a_costs_mark_the_person_changed_or_made_since(self):
        for since in ({"pay:h:fictional": "FSA"}, {"pay:h:fictional": None, "pay:h:their own": "HSA"}):
            with self.subTest(since):
                pid, _ = self.there_before()
                j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": {"marks": CORRECTIONS["marks"]}}).encode()})
                with mode.database() as db:
                    (brought,) = rows_of(pid, "cost_marks")
                    with dbm.transaction(db):
                        for key, hsa in since.items():
                            oop.set_mark(db, pid, mode.person_id(), key, hsa=hsa)
                    self.assertEqual(list(rows_of(pid, "cost_marks")), [brought], "its id again")
                    theirs = oop.marks(db, pid)
                    self.undo(pid, j)
                    self.assertEqual(oop.marks(db, pid), theirs)

    def test_three_imports_undone_in_any_order(self):
        """Each replaced the same choices, with the person's own change before or after any of them, or none: whatever has
        been undone, what's there is the last that's left."""
        fields = list(itertools.permutations(["date", "test", "value", "unit"]))
        with mode.database() as db:
            me = db.execute("SELECT * FROM users").fetchone()

            def chosen(pid, n, iid):
                """Step n's own choice of each kind."""
                unitchoices.write(db, pid, me, "HGB-X", None, "g/dL", "apart", f"unit {n}", import_id=iid)
                csvmap.remember(db, pid, me, ["A", "B", "C", "D"], dict(enumerate(fields[n])), iid)
                labmap.keep_review(db, pid, "csv", {"labs": [{"name": "HGB-Z", "unit": "g/dL"}]}, {"s:0": f"Test {n}"}, me, import_id=iid)
                db.execute("UPDATE labmaps SET checked=NULL WHERE profile_id=?", (pid,))   # one still to check, which a review replaces
                crossmatch.decide(db, pid, me["id"], "f:one", "f:two", True, [n])

            def there(pid):
                """Which step's each is."""
                got = [r["value"] for r in rows_of(pid, "unit_choices").values()], [r["mapping"] for r in rows_of(pid, "csv_maps").values()], \
                      [r["target"] for r in rows_of(pid, "labmaps").values()], [r["value"] for r in rows_of(pid, "same_results").values()]
                units, maps, labs, same = [[crypto.dec(x) for x in g] for g in got]
                return [[int(json.loads(x)["to_unit"][5:]) for x in units],
                        [fields.index(tuple(json.loads(x)["columns"][str(i)] for i in range(4))) for x in maps],
                        [int(x[5:]) for x in labs], [json.loads(x)["sides"][0] for x in same]]
            for own in itertools.product((False, True), repeat=4):   # the person's: before the first, after each
                for order in itertools.permutations(range(3)):
                    with self.subTest(own=own, order=order):
                        with dbm.transaction(db):
                            pid = db.execute("INSERT INTO profiles(name, created, records_rev) SELECT name, created, 0 FROM profiles LIMIT 1").lastrowid
                            steps, iids = [], []   # [(its number, its import)]
                            for k in range(4):
                                if own[k]:
                                    steps.append((len(steps), None))
                                    chosen(pid, *steps[-1])
                                if k < 3:
                                    was = phone_undo.before(db, pid)
                                    iids.append(records.store(db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload", fmt="csv"))
                                    steps.append((len(steps), iids[-1]))
                                    chosen(pid, *steps[-1])
                                    phone_undo.keep(db, pid, iids[-1], was)
                        for k in order:
                            history.undo(db, pid, iids[k], me)
                            steps = [x for x in steps if x[1] != iids[k]]
                            self.assertEqual(there(pid), [[steps[-1][0]] if steps else []] * 4)

    def test_brought_again_after_the_person_removed_it(self):
        """The same corrections brought by each of two or three imports, removed by the person in between: they're the last
        one's that's there, and go with it alone, whatever the order."""
        stamped = {k: [{**x, "at": 1700000000 + n} for n, x in enumerate(v)] for k, v in CORRECTIONS.items()}
        for order in (*itertools.permutations(range(2)), *itertools.permutations(range(3))):
            with self.subTest(order=order):
                pid, _ = self.there_before()
                own = state(pid)["marks"]
                ids, brought = [], []
                with mock.patch.object(dbm, "now", lambda at=dbm.now(): at):   # weakened: all in one second, so each brings the very same rows
                    for n in range(len(order)):
                        if n:
                            with mode.database() as db, dbm.transaction(db):
                                for t in MARKS:
                                    db.executemany(f"DELETE FROM {t} WHERE id=?", [(i,) for i in rows_of(pid, t) if i not in own[t]])
                        data = {**FILE, "events": [*FILE["events"], {**EXTRA, "id": 20 + n, "key": f"f:v{20 + n}", "t": f"2025-07-0{n + 1}"}], "corrections": stamped}
                        ids.append(self.added(pid, {"export.zip": zipped({"data.json": json.dumps(data)})})["import_id"])
                        brought.append(self.prints(pid))
                self.assertEqual(brought, brought[:1] * len(order), "the very same")
                for t in MARKS:
                    self.assertGreater(len(brought[0][t]), len(own[t]), t)
                left = set(range(len(order)))
                for k in order:
                    last = max(left) == k
                    self.undo(pid, {"import_id": ids[k]})
                    left.discard(k)
                    if last:
                        break
                    self.assertEqual(self.prints(pid), brought[0], "the last one's still")
                self.assertEqual(state(pid)["marks"], own)
                for k in left:
                    self.undo(pid, {"import_id": ids[k]})
                self.assertEqual(state(pid)["marks"], own)

    def prints(self, pid):
        with mode.database() as db:
            return {t: sorted(phone_undo._of(t, r) for r in rows.values()) for t, rows in phone_undo.rows(db, pid).items() if t in MARKS}

    COLUMNS = [dict(zip("0123", x)) for x in (("date", "test", "value", "unit"), ("date", "test", "value"), ("date", "unit", "value", "test"))]

    def matched(self, pid, n, columns=None):
        """A spreadsheet of the same headers, its nth, added through the routes: its columns matched as COLUMNS[columns] at
        its review, or read as they were matched before (None). -> its import."""
        def answered(j, answers):
            r = inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/review", {"answers": answers})
            self.assertEqual((r.status_code, r.json().get("can_add")), (200, True), r.body)
            self.assertEqual(pressed(pid, j["id"]).status_code, 200)   # read again with them
            return ended(pid, j["id"], "preview")
        j = self.reviewed(pid, {"odd.csv": f"When,What,How much,Of\n2025-0{n + 1}-01,Ferritin,4{n},ng/mL\n".encode()})
        if columns is not None:
            if not j["columns"]:
                j = answered(j, {"columns": "yes"})
            j = answered(j, {"column:0:unit": "none", **{f"column:0:{f}": i for i, f in self.COLUMNS[columns].items()}})
        self.assertFalse(j["columns"], j)
        j = saved(pid, j["id"])
        self.assertEqual(j["state"], "done", j)
        return j["import_id"]

    def match(self, pid):
        """Which of COLUMNS is remembered, or None."""
        got = [json.loads(crypto.dec(r["mapping"]))["columns"] for r in rows_of(pid, "csv_maps").values()]
        self.assertLessEqual(len(got), 1)
        return self.COLUMNS.index(got[0]) if got else None

    def test_a_choice_stays_while_an_import_that_made_or_used_it_does(self):
        """Through the routes. steps: each import's own match, or None where it was read with the one there was; theirs: the
        person's own, before them all. What's there is the last whose maker or one of its users still is."""
        for theirs in (None, 2):
            for steps in ((0, None), (0, None, 1), (0, None, None), (0, None, 1, None)):
                orders = list(itertools.permutations(range(len(steps))))
                for order in orders if len(steps) < 4 else orders[::5]:
                    with self.subTest(theirs=theirs, steps=steps, order=order):
                        pid = new_profile()
                        if theirs is not None:
                            with mode.database() as db, dbm.transaction(db):
                                csvmap.remember(db, pid, None, ["When", "What", "How much", "Of"], {int(i): f for i, f in self.COLUMNS[theirs].items()}, None)
                        ids, of = [], []   # of: which match each import made or used
                        for n, c in enumerate(steps):
                            ids.append(self.matched(pid, n, c))
                            of.append(c if c is not None else of[-1])
                        left = dict(enumerate(of))
                        self.assertEqual(self.match(pid), of[-1])
                        for k in order:
                            self.undo(pid, {"import_id": ids[k]})
                            del left[k]
                            self.assertEqual(self.match(pid), max(left.values(), default=theirs))

    def test_a_used_choice_of_each_kind(self):
        """As the columns above, a unit choice and a lab name match, as a save notes them; and the person's own, used and never
        made at a review, stays."""
        for made in (True, False):
            for order in ((0, 1), (1, 0)):
                with self.subTest(made=made, order=order), mode.database() as db:
                    pid, me = new_profile(), db.execute("SELECT * FROM users").fetchone()
                    iids = []
                    for n in range(2):
                        with dbm.transaction(db):
                            was = phone_undo.before(db, pid) if made or n else None
                            iid = records.store(db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload", fmt="csv")
                            if n == 0:
                                unitchoices.write(db, pid, me, "HGB-X", None, "g/dL", "apart", "g/L", import_id=iid if made else None)
                                labmap.keep_review(db, pid, "csv", {"labs": [{"name": "HGB-Z", "unit": "g/dL"}]}, {"s:0": "Hemoglobin"}, me,
                                                   import_id=iid if made else None)
                                was = was or phone_undo.before(db, pid)
                                used = {}
                            else:
                                used = {t: list(rows_of(pid, t)) for t in ("unit_choices", "labmaps")}
                                unitchoices.used(db, used["unit_choices"])
                                labmap.used(db, used["labmaps"])
                            phone_undo.keep(db, pid, iid, was, used)
                            iids.append(iid)
                    for n, k in enumerate(order):
                        history.undo(db, pid, iids[k], me)
                        self.assertEqual([len(rows_of(pid, t)) for t in ("unit_choices", "labmaps")], [int(not made or n == 0)] * 2)

    def test_three_imports_saved_and_undone_each_way(self):
        """The same choice replaced at three reviews in turn, through the routes and jobs._save."""
        for theirs in (2, None):
            for order in ((0, 1, 2), (2, 1, 0)):
                with self.subTest(theirs=theirs, order=order):
                    pid, picked = new_profile(), (0, 1, 0)
                    if theirs is not None:
                        with mode.database() as db, dbm.transaction(db):
                            csvmap.remember(db, pid, None, ["When", "What", "How much", "Of"], {int(i): f for i, f in self.COLUMNS[theirs].items()}, None)
                    ids = [self.matched(pid, n, c) for n, c in enumerate(picked)]
                    left = [0, 1, 2]
                    for k in order:
                        self.undo(pid, {"import_id": ids[k]})
                        left.remove(k)
                        self.assertEqual(self.match(pid), picked[left[-1]] if left else theirs)

    def test_records_two_imports_hold_go_with_the_first(self):
        """An import saves only what's new, so what an earlier one brought goes with that one, records and corrections alike."""
        pid = new_profile()
        data = {**FILE, "corrections": CORRECTIONS}
        first = self.added(pid, {"data.json": json.dumps(data).encode()})
        self.added(pid, {"data.json": json.dumps({**data, "events": [*FILE["events"], EXTRA]}).encode()})
        self.undo(pid, first)
        now = state(pid)
        self.assertEqual([e["title"] for e in now["records"]["events"]], [EXTRA["title"]])
        self.assertEqual(now["marks"], {t: {} for t in MARKS})

    def test_an_undo_that_fails_changes_nothing(self):
        pid, _ = self.there_before()
        j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
        before = state(pid)
        with mock.patch.object(records, "drop", side_effect=FULL):   # weakened: no room, half-way through the undo
            self.assertGreaterEqual(undone(pid, j["import_id"]).status_code, 500)
        self.assertEqual(state(pid), before)
        self.undo(pid, j)


if __name__ == "__main__":
    unittest.main()
