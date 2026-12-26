#!/usr/bin/env python3
"""The phone app with no room at all, not for a byte (server/phone_backup.py _is_full, _no_room; server/phone_damage.py passing).

SQLite needs files beside a database only to read it, and says that it can't open them, or that the disk fails, where there's no
room for them. The codes here are those it gave, in 3.40 and 3.54, with every file it made, lengthened, wrote or flushed refused
for want of room. Whether that's why is asked by writing a small file.

- A full phone is said to be full, at every place that says so, and nothing is said of damage or of a backup.
- With room the same errors are what they were: a database that's damaged is said to be.
- A start says so too, by the error the phone app knows, and changes nothing.
- A server asks nothing.
- One met once something was saved is never answered as if nothing was: the app is told to look before it saves again.

Fictional data only.

  python3 tests/test_phone_full.py
"""
import asyncio, contextlib, errno, logging, os, shutil, sqlite3, stat, tempfile, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_add as adding
import test_phone_key as key
import test_phone_meds as meds

from server import config, crypto, db as dbm, history, jobs, latest_seen, once, phone, phone_add, phone_backup, phone_damage, phone_meds, phone_timeline, profiles, settings   # noqa: E402

from fastapi import HTTPException   # noqa: E402

inside, database = mode.inside, mode.database
# what a phone with no room gave: a database to open and one whose log is there, a log to empty, to flush and to write
SEEN = ("SQLITE_CANTOPEN", "SQLITE_IOERR_SHMOPEN", "SQLITE_IOERR_TRUNCATE", "SQLITE_IOERR_FSYNC", "SQLITE_IOERR_WRITE")
READ = ("SQLITE_IOERR_READ", "SQLITE_IOERR_SHORT_READ", "SQLITE_CORRUPT", "SQLITE_NOTADB")   # and what damage gives
NOT_READING = (*SEEN, "SQLITE_IOERR_SHMSIZE", "SQLITE_IOERR_SHMLOCK", "SQLITE_IOERR_SHMMAP")   # of the log's index, or of a write: never of a record


def setUpModule():
    adding.setUpModule()


def tearDownModule():
    adding.tearDownModule()
    tempfile.tempdir = None


def error(name):
    """SQLite's error of that name: a new one, as what's found of one stays with it."""
    code = getattr(sqlite3, name)
    e = (sqlite3.DatabaseError if code & 0xff in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) else sqlite3.OperationalError)("no")
    e.sqlite_errorcode, e.sqlite_errorname = code, name
    return e


@contextlib.contextmanager
def no_room(call="open", code=errno.ENOSPC, asked=None):
    """No room for the file that asks: at its making, its lengthening, its writing or its flushing. asked: a list that gets each asking."""
    real, real_open, mine = getattr(os, call), os.open, set()

    def opened(path, *a, **k):
        if path != phone._room_path():
            return real_open(path, *a, **k)
        if asked is not None:
            asked.append(path)
        if call == "open":
            raise OSError(code, os.strerror(code), path)
        mine.add(fd := real_open(path, *a, **k))
        return fd

    def fails(fd, *a):
        if fd in mine:
            raise OSError(code, os.strerror(code))
        return real(fd, *a)
    with mock.patch.object(os, "open", opened), mock.patch.object(os, call, fails) if call != "open" else contextlib.nullcontext():   # weakened: a full disk's answer, for that one file
        yield


class Asked(unittest.TestCase):
    def test_each_error_with_no_room_and_with_some(self):
        for name in SEEN + READ:
            with self.subTest(name):
                with no_room():
                    self.assertTrue(phone_backup._is_full(error(name)))
                    self.assertTrue(phone_damage.passing(error(name)))
                    self.assertFalse(phone_damage.of_damage(error(name)))
                    self.assertFalse(phone_backup._corrupt(error(name)))
                self.assertFalse(phone_backup._is_full(error(name)))
                self.assertEqual(phone_damage.passing(error(name)), name in NOT_READING)
                self.assertEqual(phone_damage.of_damage(error(name)), name in ("SQLITE_CORRUPT", "SQLITE_NOTADB"))

    def test_what_says_nothing_of_a_record_is_never_damage(self):
        """So a phone that has room again a moment later, as it's asked, isn't called damaged."""
        for name in NOT_READING:
            self.assertTrue(phone_damage.passing(error(name)), name)

    def test_nothing_of_the_asking_stays(self):
        for call in ("open", "ftruncate", "write", "fsync"):
            for code, full in ((errno.ENOSPC, True), (errno.EDQUOT, True), (errno.EIO, False), (errno.EACCES, False)):
                with self.subTest(call, code=code), no_room(call, code):
                    self.assertEqual(phone_backup._is_full(error("SQLITE_IOERR_SHMOPEN")), full)
                    self.assertFalse(os.path.lexists(phone._room_path()))
        with mock.patch.object(os, "write", side_effect=MemoryError):   # weakened: too little memory as it asks
            self.assertFalse(phone_backup._is_full(error("SQLITE_IOERR_SHMOPEN")))
        self.assertFalse(os.path.lexists(phone._room_path()))

    def test_what_is_written(self):
        """Zeros alone, for the app's user alone, all of them flushed though a write takes only some."""
        real, real_sync, sizes = os.write, os.fsync, []

        def flushed(fd):
            at = os.fstat(fd)
            sizes.append((at.st_size, stat.S_IMODE(at.st_mode)))
            with open(phone._room_path(), "rb") as f:
                self.assertEqual(f.read(), bytes(phone_backup.ROOM))
            real_sync(fd)
        with mock.patch.object(os, "write", lambda fd, b: real(fd, b[:5000])), mock.patch.object(os, "fsync", flushed):   # weakened: the real ones, a part at a time and looked at
            self.assertFalse(phone_backup._is_full(error("SQLITE_CANTOPEN")))
        self.assertEqual(sizes, [(phone_backup.ROOM, 0o600)])

    def test_once_for_an_error_and_only_for_these(self):
        asked, e = [], error("SQLITE_IOERR_SHMOPEN")
        with no_room(asked=asked):
            self.assertTrue(phone_backup._is_full(e))
        self.assertTrue(phone_backup._is_full(e))   # what was cleared since made some room
        self.assertEqual(len(asked), 1)
        with no_room(asked=asked):
            for other in (error("SQLITE_BUSY"), error("SQLITE_CONSTRAINT"), error("SQLITE_NOMEM"), error("SQLITE_FULL"), ValueError("no"), MemoryError(),
                          crypto.KeyError_("no"), adding.FULL, OSError(errno.EIO, "no"), sqlite3.IntegrityError("no")):
                phone_backup._is_full(other)
            self.assertEqual(len(asked), 1)
            with mock.patch.object(config, "PHONE", False):   # weakened: a server
                self.assertFalse(phone_backup._is_full(error("SQLITE_IOERR_SHMOPEN")))
        self.assertEqual(len(asked), 1)

    def many(self):
        """Counted: how often SQLite failed, and how often it was asked whether there's room."""
        failed, asked = [], []

        def no(*a, **k):
            failed.append(1)
            raise error("SQLITE_CORRUPT")
        return failed, asked, no

    def test_once_for_a_walk_over_what_is_damaged(self):
        """Very many pages that can't be read: a small file is written once for all of them, as they're read past."""
        path = os.path.join(mode.in_folder("sanguity-phone-walk-"), "a.db")
        with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA page_size=4096")
            db.execute("CREATE TABLE t(a)")
            db.executemany("INSERT INTO t VALUES(?)", [("x" * 380,)] * 5000)   # ten in a page
        with open(path, "r+b") as f:
            for n in range(20, 480, 9):   # (the first two are the table's list of tables and its root)
                f.seek((n - 1) * 4096)
                f.write(b"\xff" * 4096)
        for full in (False, True):
            asked = []
            with self.subTest(full=full), contextlib.closing(sqlite3.connect(path)) as db, no_room(asked=asked) if full else mock.patch.object(phone_backup, "_no_room", lambda: asked.append(1) and None):   # weakened: a phone with room, counted
                read = phone_damage.Reader(db)
                if full:
                    self.assertRaises(sqlite3.DatabaseError, list, read.rows("t"))
                else:
                    self.assertGreater(len(list(read.rows("t"))), 4000)
                    self.assertEqual(read.hurt, {"t"})
                self.assertEqual(len(asked), 1)

    def test_once_for_each_look_at_a_profile(self):
        """Every table of it, every profile that damage was met in, and the check of the indexes after them."""
        failed, asked, no = self.many()
        pids = [adding.new_profile() for _ in range(3)]
        self.addCleanup(phone_damage.begins)
        with (database() as db, mock.patch.object(phone_damage.Reader, "_next", no), mock.patch.object(phone, "_wrong_indexes", no),   # weakened: SQLite's own error, for each page
              mock.patch.object(phone_backup, "_no_room", lambda: asked.append(1) and None)):   # weakened: a phone with room, counted
            for what, ask in (("unread", lambda: phone_damage.unread(db, pids[0])), ("is_damage", lambda: phone_damage.is_damage(db, pids[0], ValueError("no"))),
                              ("met", lambda: phone_damage._met.update(pids) or phone_damage.met(db)), ("people", lambda: phone_damage.people(db)[1])):
                with self.subTest(what):
                    failed.clear(), asked.clear()
                    self.assertTrue(ask())
                    self.assertGreater(len(failed), 20 if what != "met" else 60)
                    self.assertEqual(len(asked), 1)

    def test_one_a_stop_left_goes_at_the_next_start(self):
        with open(phone._room_path(), "wb") as f:
            f.write(bytes(10))
        phone.copy_before_update()
        self.assertFalse(os.path.lexists(phone._room_path()))


class Answers(unittest.TestCase):
    """Each place that says a phone is full, with the database failing as it's opened for the request."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.pid = adding.new_profile()

    def fails(self, name):
        def no(*a, **k):
            raise error(name)
        return mock.patch.object(dbm, "connect", no)   # weakened: SQLite's own error, raised where it is

    def scan(self):
        os.makedirs(pages := os.path.join(adding.PLAIN, "scan"), exist_ok=True)
        shutil.copy(os.path.join(mode.ROOT, "tests", "fixtures", "ocr", "scan.jpg"), os.path.join(pages, "0"))
        return inside("POST", f"/api/profiles/{self.pid}/phone/scan", {"pages": 1, "title": "A letter", "day": None})

    def asks(self):
        at = f"/api/profiles/{self.pid}"
        return {"a page": (lambda: inside("GET", f"{at}/phone/timeline"), phone_backup.FULL_SAID),
                "who": (lambda: inside("GET", "/api/me"), phone_backup.FULL_SAID),
                "adding": (lambda: adding.sent(self.pid, {"a.csv": adding.CSV}), phone_add.FULL_SAID),
                "the export": (lambda: inside("POST", f"{at}/phone/export"), phone_backup.FULL_SAID),
                "the backup": (lambda: inside("POST", "/api/phone/backup"), phone_backup.FULL_SAID),
                "an undo": (lambda: adding.undone(self.pid, 1), phone_backup.FULL_SAID),
                "a scan": (self.scan, phone_backup.FULL_SAID)}

    def test_with_no_room(self):
        for name in SEEN + READ:
            for what, (ask, said) in self.asks().items():
                with self.subTest(what, code=name), self.fails(name), no_room():
                    r = ask()
                    self.assertEqual((r.status_code, r.json()), (507, {"detail": said}))

    def test_with_room(self):
        for name in SEEN + READ:
            for what, (ask, _) in self.asks().items():
                with self.subTest(what, code=name), self.fails(name):
                    self.assertEqual(ask().status_code, 500)

    def test_a_new_profile(self):
        """The one person may make one, also while the settings kept can't be read, or had none make any but an admin; with no room it says that."""
        new = lambda: inside("POST", "/api/profiles", {"name": "Ben"})   # noqa: E731
        with (mock.patch.object(settings, "_read_saved", lambda why: None),   # weakened: settings that can't be read, as just after a phone was full
              mock.patch.dict(settings._saved, {"values": None, "good": None})):
            self.assertNotEqual(settings.install_value("security.profiles"), "everyone")   # (the strictest there is)
            self.assertEqual((new().status_code, inside("GET", "/api/me").json()["may_create_profiles"]), (200, True))
            with mock.patch.object(profiles, "create_profile", side_effect=error("SQLITE_FULL")):   # weakened: SQLite's own error, raised where it is
                r = new()
            self.assertEqual((r.status_code, r.json()), (507, {"detail": phone_backup.FULL_SAID}))

    def test_the_loop_never_waits_for_the_asking(self):
        """It's written and flushed on a thread, wherever the error is met: in the route, as SQLite's of two kinds, or before it."""
        where = []

        def asked():
            try:
                asyncio.get_running_loop()
                where.append("the loop")
            except RuntimeError:
                where.append("a thread")
            return True
        for at, name in ((phone_timeline, "_ready"), (once, "handle")):
            for code in ("SQLITE_CANTOPEN", "SQLITE_CORRUPT"):
                where.clear()
                with (self.subTest(name, code=code), mock.patch.object(at, name, side_effect=error(code)),   # weakened: SQLite's own error, raised where it would be
                      mock.patch.object(phone_backup, "_no_room", asked)):   # weakened: a full phone's answer, and where it's asked
                    r = inside("GET", f"/api/profiles/{self.pid}/phone/timeline") if at is phone_timeline else inside("POST", f"/api/profiles/{self.pid}/phone/export")
                    self.assertEqual((r.status_code, r.json(), where), (507, {"detail": phone_backup.FULL_SAID}, ["a thread"]))

    def test_behind_the_error_that_ended_it(self):
        def no(code, raised):
            def fails(*a, **k):
                try:
                    raise error(code)
                except sqlite3.Error:
                    raise raised("no")   # (while the first is handled, as Python keeps it)
            return fails
        for code in ("SQLITE_IOERR_SHMOPEN", "SQLITE_CANTOPEN", "SQLITE_CORRUPT", "SQLITE_FULL"):
            for raised in (ValueError, TypeError, RuntimeError):
                with self.subTest(code, raised=raised.__name__), mock.patch.object(phone_timeline, "_ready", no(code, raised)):   # weakened: SQLite's own error behind another
                    with no_room():
                        r = inside("GET", f"/api/profiles/{self.pid}/phone/timeline")
                        self.assertEqual((r.status_code, r.json()), (507, {"detail": phone_backup.FULL_SAID}))
                    r = inside("GET", f"/api/profiles/{self.pid}/phone/timeline")
                    self.assertEqual(r.status_code, {"SQLITE_FULL": 507, "SQLITE_CORRUPT": 409}.get(code, 500), r.body)
        phone_damage.begins()

    def test_a_record_that_cant_be_read(self):
        """Damage is said where there's room, and a full phone where there's none; and then damage again."""
        def no(*a, **k):
            raise error(name)
        for name in READ:
            with self.subTest(name), mock.patch.object(phone_damage, "_unread", no), mock.patch("server.phone_timeline._ready", no):   # weakened: SQLite's own error as the records are read
                ask = self.asks()["a page"][0]
                with no_room():
                    self.assertEqual((ask().status_code, ask().json()), (507, {"detail": phone_backup.FULL_SAID}))
                r = ask()
                self.assertEqual((r.status_code, r.json().get("damaged")), (409, True), r.body)
        phone_damage.begins()

    def test_as_its_made(self):
        """The same as a backup, an export, an undo and what's added are under way."""
        from server import phone_export, uploads
        asks = self.asks()
        for on, fn, what in ((phone_backup, "_rows_fit", "the backup"), (phone_backup, "_refuse_damaged", "the backup"), (phone, "_wrong_indexes", "the backup"),
                             (phone_export, "_packed", "the export"), (phone_export, "_faults", "the export"), (history, "undo", "an undo"),
                             (uploads, "create", "adding"), (uploads, "create", "a scan")):
            said = phone_add.SCAN_FULL_SAID if what == "a scan" else asks[what][1]
            for name in ("SQLITE_IOERR_SHMOPEN", "SQLITE_CORRUPT"):
                with self.subTest(what, at=fn, code=name), mock.patch.object(on, fn, side_effect=error(name)), no_room():   # weakened: SQLite's own error, raised where it would be
                    r = asks[what][0]()
                    self.assertEqual((r.status_code, r.json()), (507, {"detail": said}))

    def test_a_jobs_end(self):
        for name in SEEN + READ:
            with self.subTest(name), mock.patch.object(jobs, "_read", side_effect=error(name)):   # weakened: SQLite's own error, raised where it would be
                with no_room():
                    self.assertEqual(adding.ended(self.pid, adding.sent(self.pid, {"a.csv": adding.CSV}).json()["id"])["message"], phone_add.FULL_SAID)

    def test_asked_before_what_was_added_goes(self):
        """What's cleared makes room, so an error is asked about first."""
        from server import uploads
        real, gone = phone_add._drop, []

        def dropped(*a):
            gone.append(1)
            return real(*a)

        def asked():
            return not gone
        for what, said in (("adding", phone_add.FULL_SAID), ("a scan", phone_add.SCAN_FULL_SAID)):
            gone.clear()
            with (self.subTest(what), mock.patch.object(phone_backup, "_no_room", asked), mock.patch.object(phone_add, "_drop", dropped),   # weakened: a phone with room once something went
                  mock.patch.object(uploads, "finish", side_effect=error("SQLITE_IOERR_WRITE"))):   # weakened: SQLite's own error
                r = self.asks()[what][0]()
                self.assertEqual((r.status_code, r.json(), gone), (507, {"detail": said}, [1]))

    def test_the_check_couldnt_be_made(self):
        """It's no fault that was found, so nobody is told of one."""
        self.addCleanup(setattr, phone, "_sound", True)
        for name in ("SQLITE_CORRUPT", "SQLITE_NOTADB", "SQLITE_IOERR_SHMOPEN"):
            with self.subTest(name), mock.patch.object(phone, "_wrong_indexes", side_effect=[error(name), error(name)]):   # weakened: SQLite's own errors
                with no_room():
                    self.assertIsNone(phone._mended(False))
                self.assertIs(phone._mended(False), None if name == "SQLITE_IOERR_SHMOPEN" else False)


class Saved(unittest.TestCase):
    """A phone that's full as an answer is read, once what was asked for is saved; and as it's saved, when nothing is."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        moment = meds.now(meds.NOON)
        moment.start()
        self.addCleanup(moment.stop)
        meds.settle()

    def full(self, after, name="SQLITE_FULL"):
        """The database with no room left: for the first read after a commit, or for the commit."""
        class Full(dbm.Connection):
            saved = False

            def execute(self, sql, *a):
                word = sql.split(None, 1)[0]
                if word == "COMMIT" and not after and self.total_changes or self.saved and word == "SELECT":
                    raise error(name)
                got = super().execute(sql, *a)
                self.saved = self.saved or word == "COMMIT" and self.total_changes > 0   # (a read's own ends with one too)
                return got
        return mock.patch.object(dbm, "Connection", Full)   # weakened: SQLite's own error, raised where it would be

    WHAT = ("a new medication", "a new schedule", "a changed schedule", "a dose", "a correction", "an undo")

    def asked(self, what):
        """What asks for it, in a profile of its own, what's kept of it, and how many more there are once it's done."""
        pid = adding.new_profile()
        if what == "an undo":   # (of a file picked: its name is read last)
            iid = adding.saved(pid, adding.ended(pid, adding.sent(pid, {"a.csv": adding.CSV}).json()["id"], "preview")["id"])["import_id"]
            return lambda: adding.undone(pid, iid), lambda: self.rows("imports", pid), -1
        meds.bring(pid, meds.listed(meds.med("Fictionamide 10 mg tablet", "2026-06-01")))
        meds.line(pid, "fictionamide", ("08:00", "20:00"), [meds.ONE] * 2)
        at = f"/api/profiles/{pid}"
        there = inside("GET", schedule := f"{at}/phone/medications/{phone_meds.ref('fictionamide')}/schedule").json()
        line, new = there["lines"][0], there["new"]
        dose = inside("GET", f"{at}/phone/medications").json()["today"][0]["id"]
        event = self.rows("events", pid)[0][0]
        return {"a new medication": (lambda: inside("POST", f"{at}/medications/own", {"name": "Vitamin D", "start": "2026-11-01"}), lambda: self.rows("med_entries", pid), 1),
                "a new schedule": (lambda: inside("POST", schedule, new), lambda: self.rows("med_reminders", pid), 1),
                "a changed schedule": (lambda: inside("PUT", f"{schedule}/{line['id']}", {**line, "until": "2027-01-31"}), lambda: self.rows("med_reminders", pid), 0),
                "a dose": (lambda: meds.tap(pid, dose), lambda: self.rows("med_doses", pid), 1),
                "a correction": (lambda: inside("POST", f"{at}/edits", {"action": "rename", "event": event, "title": "Fictionamide XR"}), lambda: self.rows("edits", pid), 1)}[what]

    def rows(self, table, pid):
        with database() as db:
            return [tuple(r) for r in db.execute(f"SELECT * FROM {table} WHERE profile_id=? ORDER BY id", (pid,))]

    def test_once_it_is_saved(self):
        self.addCleanup(phone_damage.begins)
        for name, room, said in (("SQLITE_FULL", no_room, phone_backup.LOOK_SAID), ("SQLITE_IOERR_SHMOPEN", no_room, phone_backup.LOOK_SAID),
                                 ("SQLITE_CORRUPT", contextlib.nullcontext, once.MAYBE_SAID), ("SQLITE_BUSY", contextlib.nullcontext, once.MAYBE_SAID)):
            for what in self.WHAT:
                with self.subTest(what, code=name):
                    ask, kept, more = self.asked(what)
                    was = kept()
                    with self.full(True, name), room():
                        r = ask()
                    self.assertEqual((r.status_code, r.json()), (500, {"detail": said}))
                    self.assertEqual(len(kept()), len(was) + more)
                    self.assertNotEqual(kept(), was)

    def again(self, what):
        """What sends one of these with a key, and how many there are."""
        if what == "a new person":
            def people():
                with database() as db:
                    return db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
            return lambda k: inside("POST", "/api/profiles", {"name": "Ben"}, {"x-sanguity-once": k}), people
        pid = adding.new_profile()
        if what == "a new medication":
            path, body, table = "medications/own", {"name": "Vitamin D", "start": "2026-11-01"}, "med_entries"
        else:
            meds.bring(pid, meds.listed(meds.med("Fictionamide 10 mg tablet", "2026-06-01")))
            path, table = f"phone/medications/{phone_meds.ref('fictionamide')}/schedule", "med_reminders"
            body = inside("GET", f"/api/profiles/{pid}/{path}").json()["new"]
        return lambda k: inside("POST", f"/api/profiles/{pid}/{path}", body, {"x-sanguity-once": k}), lambda: len(self.rows(table, pid))

    def test_sent_again(self):
        """With its key, one that was saved isn't made twice, whatever its answer failed of; one that wasn't is tried as sent."""
        def after(e):
            real = dbm.transaction

            @contextlib.contextmanager
            def then(db):
                with real(db):
                    yield db
                raise e()
            return mock.patch.object(dbm, "transaction", then)   # weakened: the real one, then an error as an answer is made
        for what in ("a new medication", "a new schedule", "a new person"):
            for n, (fails, said) in enumerate(((lambda: error("SQLITE_FULL"), phone_backup.LOOK_SAID), (lambda: error("SQLITE_BUSY"), once.MAYBE_SAID),
                                               (lambda: error("SQLITE_CORRUPT"), once.MAYBE_SAID), (lambda: ValueError("no"), once.MAYBE_SAID))):
                with self.subTest(what, fails=n):
                    send, many = self.again(what)
                    was, key = many(), f"{what} {n}"
                    with self.full(False):
                        self.assertEqual((send(key).status_code, many()), (507, was))
                    with after(fails):
                        r = send(key)
                    for r in (r, send(key), send(key)):
                        self.assertEqual((r.status_code, r.json(), many()), (500, {"detail": said}, was + 1))
                    self.assertIn(send(key + " another").status_code, (200, 201))
                    self.assertEqual(many(), was + 2)

    def test_sent_again_while_it_still_fails(self):
        """Who asks can't be told then, so neither can what was made: it's never that nothing was. Who isn't let in is refused."""
        for name, room, said in (("SQLITE_FULL", no_room, phone_backup.LOOK_SAID), ("SQLITE_BUSY", contextlib.nullcontext, once.MAYBE_SAID)):
            for lost in (True, False):   # its first answer was the 500, or the 201 that never came
                with self.subTest(name, lost=lost):
                    send, many = self.again("a new medication")
                    key, unread = f"{name} {lost}", mock.patch.object(dbm.Connection, "execute", side_effect=[error(name) for _ in range(9)], create=True)   # weakened: SQLite's own error, for every read
                    with self.full(True, name) if lost else contextlib.nullcontext(), room():
                        self.assertEqual(send(key).status_code, 500 if lost else 201)
                    with unread, room():
                        r = send(key)
                    self.assertEqual((r.status_code, r.json(), many()), (500, {"detail": said}, 1))
                    self.assertEqual((send(key).status_code, many()), (500 if lost else 201, 1))
        with mock.patch.object(mode.main, "_still_let_in", return_value=False), mock.patch.object(mode.main, "need", side_effect=HTTPException(403, "No.")), \
                mock.patch("server.routes_phone_own.need", side_effect=HTTPException(403, "No.")):   # weakened: who has no access any more
            self.assertEqual((send(key).status_code, many()), (403, 1))

    def test_cancelled_once_it_is_saved(self):
        """It has no answer, and the same sent again is told to look."""
        send, many = self.again("a new medication")
        real = mode.main._answered

        async def cancelled(*a):
            await real(*a)
            raise asyncio.CancelledError
        with mock.patch.object(mode.main, "_answered", cancelled), contextlib.suppress(asyncio.CancelledError, IndexError):   # weakened: the real one, cancelled as it ends
            send("cancelled")
        r = send("cancelled")
        self.assertEqual((r.status_code, r.json(), many()), (500, {"detail": once.MAYBE_SAID}, 1))

    def test_as_it_is_saved(self):
        self.addCleanup(phone_damage.begins)
        for name, status, flag in (("SQLITE_FULL", 507, None), ("SQLITE_CORRUPT", 409, "damaged"), ("SQLITE_BUSY", 503, "busy")):
            for what in self.WHAT:
                with self.subTest(what, code=name):
                    ask, kept, _ = self.asked(what)
                    was = kept()
                    with self.full(False, name):
                        r = ask()
                    self.assertEqual((r.status_code, {k for k in r.json() if k != "detail"}, kept()), (status, {flag} - {None}, was))
                    if not flag:
                        self.assertEqual(r.json()["detail"], phone_backup.FULL_SAID)

    def test_a_no_of_a_routes_own(self):
        """It stays, whatever was saved before it; and a bug is raised to the caller once it's answered, as any."""
        pid = adding.new_profile()

        def then(e):
            def fails(db, *a, **k):
                with dbm.transaction(db):
                    dbm.meta_set(db, "a.note", str(e))
                raise e
            return mock.patch.object(latest_seen, "leave", fails)   # weakened: something saved, then what's raised
        path = f"/api/profiles/{pid}/latest/seen"
        with then(HTTPException(409, "No.")):
            r = inside("PUT", path, {"import": 0})
        self.assertEqual((r.status_code, r.json()), (409, {"detail": "No."}))
        raised, app = [], mode.main.app

        async def heard(*a):
            try:
                await app(*a)
            except ValueError as e:
                raised.append(e)
                raise
        with then(ValueError("a bug")):
            r = mode.Inside(heard)("PUT", path, {"import": 0})
        self.assertEqual((r.status_code, r.json(), [(str(e), e.sanguity_route) for e in raised]),
                         (500, {"detail": once.MAYBE_SAID}, [("a bug", "PUT /api/profiles/{pid}/latest/seen")]))

    def test_what_a_route_says_itself(self):
        """A scan is saved in steps. Its pages stay until it's a document, so before that nothing was; the last one saves it."""
        from server import doc_add
        real, answers = doc_add.add, Answers()
        answers.pid = adding.new_profile()

        def then(e):
            def fails(*a, **k):
                real(*a, **k)
                raise e
            return mock.patch.object(doc_add, "add", fails)   # weakened: the real one, then a disk's or SQLite's own error
        with mock.patch.object(doc_add, "_store", side_effect=error("SQLITE_FULL")):   # weakened: SQLite's own error, raised where it is
            r = answers.scan()
        self.assertEqual((r.status_code, r.json()), (507, {"detail": phone_add.SCAN_FULL_SAID}))
        for e, said in ((error("SQLITE_FULL"), phone_backup.LOOK_SAID), (OSError(errno.EIO, "no"), once.MAYBE_SAID)):
            answers.pid = adding.new_profile()
            with self.subTest(said), then(e):
                r = answers.scan()
                self.assertEqual((r.status_code, r.json()), (500, {"detail": said}))
                with database() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM documents WHERE profile_id=?", (answers.pid,)).fetchone()[0], 1)

    def test_a_job_that_is_saved(self):
        """What can't be cleared away after it is no failure of it: the files it's from stay."""
        for e in (OSError(errno.ENOSPC, "no"), error("SQLITE_CORRUPT"), ValueError("no")):
            with self.subTest(type(e).__name__):
                self.job_saved(e)

    def job_saved(self, e):
        pid, real, failed = adding.new_profile(), jobs._remove_preview, []

        def no(*a, **k):
            if failed:
                return real(*a, **k)
            failed.append(1)
            raise e
        jid = adding.ended(pid, adding.sent(pid, {"a.csv": adding.CSV}).json()["id"], "preview")["id"]
        files = adding.sealed_files(pid)
        with mock.patch.object(jobs, "_remove_preview", no):   # weakened: an error for the first file that goes
            self.assertEqual(adding.saved(pid, jid)["state"], "done")
            jobs.stop(), jobs.start()   # (its worker is done with it)
        self.assertEqual((failed, adding.sealed_files(pid), len(files)), ([1], files, 1))

    def test_what_saves_nothing_of_theirs(self):
        """A transaction that changed nothing, and a page, though the phone notes something of its own as it's read."""
        pid = adding.new_profile()

        def no(note):
            def fails(db, *a, **k):
                with dbm.transaction(db):
                    if note:
                        dbm.meta_set(db, "a.note", "1")
                raise error("SQLITE_FULL")
            return fails
        for ask, at, note in ((lambda: inside("PUT", f"/api/profiles/{pid}/latest/seen", {"import": 0}), (latest_seen, "leave"), False),
                              (lambda: inside("GET", f"/api/profiles/{pid}/phone/timeline"), (phone_timeline, "_ready"), True)):
            with self.subTest(at[1]), mock.patch.object(*at, no(note)):   # weakened: SQLite's own error, after a transaction
                r = ask()
                self.assertEqual((r.status_code, r.json()), (507, {"detail": phone_backup.FULL_SAID}))


NO_ROOM = ("import errno, os, sqlite3\nreal_open = os.open\n"
           "def none(p, *a, **k):\n    if p == phone._room_path():\n        raise OSError(errno.ENOSPC, 'no', p)\n    return real_open(p, *a, **k)\n"
           "os.open = none\n")
FAILS = ("import sqlite3\nreal = sqlite3.connect\nseen = []\ndef no(p, *a, **k):\n    if 'sanguity.db' in str(p):\n        seen.append(p)\n"
         "        if len(seen) >= {}:\n            e = sqlite3.{}('no')\n            e.sqlite_errorcode = sqlite3.{}\n            raise e\n"
         "    return real(p, *a, **k)\nsqlite3.connect = no\n")


class Start(unittest.TestCase):
    """Each start in a process of its own."""

    def test_a_start_with_no_room(self):
        tmp = key.folder("no-room-")
        self.assertIsNone(key.start(tmp, then=key.PROFILE)["stopped"])
        before, full = mode.files(tmp), {"stopped": "OSError", "why": None, "words": "[Errno 28] No space left on device", "errno": errno.ENOSPC}
        for at in (1, 2, 3):   # check_install's look, the check of the database and the next
            for kind, code in (("OperationalError", "SQLITE_CANTOPEN"), ("OperationalError", "SQLITE_IOERR_SHMOPEN"), ("DatabaseError", "SQLITE_CORRUPT")):
                with self.subTest(at=at, code=code):
                    self.assertEqual(key.start(tmp, first=NO_ROOM + FAILS.format(at, kind, code)), full)
                    self.assertEqual(mode.files(tmp), before)
        self.assertEqual(key.start(tmp, first=FAILS.format(1, "DatabaseError", "SQLITE_CORRUPT"))["stopped"], "DatabaseError")   # with room, as it was
        self.assertIsNone(key.start(tmp)["stopped"])

    def test_a_stop_of_the_apps_own(self):
        """What the start says in SQLite's place, that the database is damaged or couldn't be checked, is a full phone's then too."""
        tmp = key.folder("own-stop-")
        self.assertIsNone(key.start(tmp, then=key.PROFILE)["stopped"])
        for kind in ("DatabaseError(phone.DAMAGED_SAID)", "OperationalError(phone.UNCHECKED_SAID)"):
            stops = f"import sqlite3\ndef no(db):\n    raise sqlite3.{kind}\nphone.on_start = no\n"
            self.assertEqual(key.start(tmp, first=NO_ROOM + stops)["errno"], errno.ENOSPC)
            self.assertEqual(key.start(tmp, first=stops)["stopped"], kind.partition("(")[0])
        broken = "def no(db):\n    raise ValueError('no')\nphone.on_start = no\n"
        self.assertEqual(key.start(tmp, first=NO_ROOM + broken)["stopped"], "ValueError")   # no error of a database's

    def test_the_copy_before_an_update(self):
        """What it had made goes, and makes room: it's asked first."""
        tmp = key.folder("no-copy-")
        key.older(tmp)
        before = mode.files(tmp)
        first = ("import sqlite3\nreal = sqlite3.connect\ndef no(p, *a, **k):\n    if str(p).endswith('.part'):\n        e = sqlite3.OperationalError('no')\n"
                 "        e.sqlite_errorcode = sqlite3.SQLITE_IOERR_WRITE\n        raise e\n    return real(p, *a, **k)\nsqlite3.connect = no\n"
                 "import server.phone_backup as x\nx._no_room = lambda: os.path.lexists(phone._copy_path() + '.part')\nimport os\n")
        self.assertEqual(key.start(tmp, first=first)["errno"], errno.ENOSPC)
        self.assertEqual(mode.files(tmp), before)


if __name__ == "__main__":
    unittest.main()
