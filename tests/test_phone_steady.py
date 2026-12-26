#!/usr/bin/env python3
"""What the phone app's engine does when something is wrong, or the phone is elsewhere.

- A database that isn't sound, with an index that can't be made right: nothing is deleted, no second person or setup code is made,
  the documents still follow the data folder, and the person is told (server/phone.py).

- Another time zone: with none chosen in the settings, a day and a time are the phone's own zone at that moment, wherever it was
  when it was last asked, and on both sides of a change of the clocks (server/clock.py HERE).

- One damaged row: a schedule line or a setting that can't be read costs itself, is said, and a line can be removed
  (server/med_reminders.py, server/phone_schedule.py, server/settings.py).

- Who is who: a profile's own mark, the same under another name, another for another profile with its number (/api/me).

- What's logged of an error: its kind and where in the engine, no path of the phone (server/tracebacks.py).

Fictional data only.

  python3 tests/test_phone_steady.py
"""
import datetime, json, logging, os, shutil, sqlite3, sys, tempfile, threading, time, unittest
from unittest import mock
from zoneinfo import ZoneInfo

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_add as adding
import test_phone_key as key
import test_phone_meds as made

from server import clock, config, crypto, db as dbm, history, jobs, journal, journal_photos, main, manual_items, measures, med_log, med_reminders, med_supply, preview   # noqa: E402
from server import phone, phone_add, phone_backup, phone_meds, records, routes_meds, series, server_settings, settings, supply, uploads, watch_store   # noqa: E402

inside, database = mode.inside, mode.database
start, opened, path, A = key.start, key.opened, key.path, key.A


def setUpModule():
    adding.setUpModule()


def tearDownModule():
    adding.tearDownModule()
    tempfile.tempdir = None


def lost(db, *names):
    """Each of these indexes, of one column of text that's the table's own rule, made to hold nothing."""
    for name in names:
        empty = "sqlite_autoindex_devices_1"   # of the same shape, and of a table a phone has no rows in
        roots = dict(db.execute("SELECT name, rootpage FROM sqlite_master WHERE name IN (?, ?)", (name, empty)))
        db.execute("CREATE TABLE IF NOT EXISTS spare(x)")   # (its own copy of the empty page would be shared by two)
        db.execute("PRAGMA writable_schema=ON")
        db.executemany("UPDATE sqlite_master SET rootpage=? WHERE name=?", [(roots[empty], name), (roots[name], empty)])
        db.execute("PRAGMA writable_schema=RESET")
        db.execute("DROP TABLE spare")


def unsound(db):
    """A fault no start can put right, so that no index is made again either."""
    key.faulty(db)


class Start(unittest.TestCase):
    """Each start in a process of its own, on a folder of its own."""

    def phone(self, name, then="pass"):
        tmp = key.folder(name)
        self.assertEqual(start(tmp, then=f"{key.PROFILE}; {then}"), {"stopped": None})
        return tmp

    def rows(self, tmp, sql, *args):
        with opened(path(tmp)) as db:
            return [tuple(r) for r in db.execute(sql, args)]

    def test_documents_follow_the_folder_whatever_an_index_says(self):
        """The note of where the folder was, missing from its index, would be taken for none, and made anew: the documents would
        never follow, and once the index is right their files would be nobody's."""
        paths = "db.executemany(\"INSERT INTO documents(id, profile_id, path, ext) VALUES(?, 1, ?, 'txt')\", " \
                "[(n, crypto.enc(os.path.join(os.path.realpath(config.DATA_DIR), 'profiles/1/uploads/1', n))) for n in 'ab'])"
        read = "print('PATHS ' + json.dumps([crypto.dec(r[0]) for r in db.execute('SELECT path FROM documents')]))"
        tmp = self.phone("follow-", "import os; " + paths)
        up = os.path.join("profiles", "1", "uploads", "1")
        os.makedirs(os.path.join(tmp, up))
        with open(os.path.join(tmp, up, "a"), "wb") as f:
            f.write(b"made up")
        with opened(path(tmp)) as db:
            db.execute("INSERT INTO uploads(id, profile_id, created, state) VALUES(1, 1, 0, 'ready')")
            lost(db, "sqlite_autoindex_meta_1")
            unsound(db)
        moved = tmp + "-moved"
        self.addCleanup(shutil.rmtree, moved, True)
        shutil.move(tmp, moved)
        for sound in (False, True):
            if sound:
                with opened(path(moved)) as db:
                    db.execute("PRAGMA writable_schema=ON")
                    db.execute("UPDATE sqlite_master SET sql=replace(sql, ?, '') WHERE name='profiles'", (" CHECK(name<>'Olive')",))
                    db.execute("PRAGMA writable_schema=RESET")
            with self.subTest(sound=sound):
                note = os.path.join(moved, "paths.json")
                then = read.replace("print('PATHS ' + ", f"open({note!r}, 'w').write(").strip()
                self.assertEqual(start(moved, then=then), {"stopped": None})
                with open(note) as f:
                    self.assertEqual(json.load(f), [os.path.join(os.path.realpath(moved), up, n) for n in "ab"])
                self.assertTrue(os.path.exists(os.path.join(moved, up, "a")))
                self.assertEqual(self.rows(moved, "SELECT k, COUNT(*) FROM meta GROUP BY k HAVING COUNT(*)>1"), [])
        self.assertEqual(self.rows(moved, "PRAGMA integrity_check"), [("ok",)])
        kept = json.loads(self.rows(moved, "SELECT v FROM meta WHERE k='phone_folder'")[0][0])
        self.assertEqual(kept, [os.path.realpath(moved)])

    def test_the_person_is_the_one_there_is(self):
        """An index of the accounts that says there are none makes no second person and no setup code."""
        tmp = self.phone("person-")
        before = self.rows(tmp, "SELECT id, username FROM users NOT INDEXED")
        with opened(path(tmp)) as db:
            lost(db, "sqlite_autoindex_users_1")
            unsound(db)
            self.assertIsNone(db.execute("SELECT 1 FROM users LIMIT 1").fetchone())
        note = os.path.join(tmp, "me.json")
        self.assertEqual(start(tmp, then=f"open({note!r}, 'w').write(json.dumps(phone.session(db)['id']))"), {"stopped": None})
        with open(note) as f:
            self.assertEqual(json.load(f), before[0][0])
        self.assertEqual(self.rows(tmp, "SELECT id, username FROM users NOT INDEXED"), before)
        self.assertEqual(self.rows(tmp, "SELECT 1 FROM meta NOT INDEXED WHERE k='setup_code'"), [])

    def test_accounts_that_cant_be_seen_make_no_second_person(self):
        """With a note of who the person was they're made again as that one; without it the start stops."""
        for noted in (True, False):
            tmp = self.phone(f"nobody-{noted}-")
            before = self.rows(tmp, "SELECT id, username FROM users")
            with opened(path(tmp)) as db:
                unsound(db)
                db.execute("INSERT INTO memberships(user_id, profile_id, role) SELECT id, 1, 'owner' FROM users")
                db.execute("UPDATE sqlite_sequence SET seq=seq+7 WHERE name='users'")   # the id the next would get
                db.execute("DELETE FROM users")
                if not noted:
                    db.execute("DELETE FROM profiles")   # (else it's taken for someone else's data)
                    db.execute("DELETE FROM meta WHERE k='phone_person'")
            said = start(tmp)
            self.assertEqual((said["stopped"], said.get("words")), (None, None) if noted else ("DatabaseError", phone.DAMAGED_SAID))
            self.assertEqual(self.rows(tmp, "SELECT id, username FROM users"), before if noted else [])

    def test_what_a_restore_replaced_stays(self):
        """Until a sound database has opened in its place: that start stops, and the mark stays too."""
        tmp = self.phone("replaced-")
        replaced = tmp + ".replaced"
        os.makedirs(replaced)
        self.addCleanup(shutil.rmtree, replaced, True)
        with open(os.path.join(tmp, phone_backup.READY), "w") as f:
            f.write("{}")
        with opened(path(tmp)) as db:
            unsound(db)
        said = start(tmp)
        self.assertEqual((said["stopped"], said["words"]), ("DatabaseError", phone.DAMAGED_SAID))
        self.assertEqual((os.path.isdir(replaced), os.path.exists(os.path.join(tmp, phone_backup.READY))), (True, True))
        shutil.rmtree(replaced)   # with nothing to lose it opens
        self.assertEqual(start(tmp), {"stopped": None})
        self.assertFalse(os.path.exists(os.path.join(tmp, phone_backup.READY)))

    def test_a_restore_opens_though_its_check_failed_once(self):
        """A check that couldn't be made is made again before the start says anything: a passing error stops nothing, and one
        that lasts isn't called damage. What was replaced stays until a check says it may go."""
        for lasts in (False, True):
            with self.subTest(lasts=lasts):
                tmp = self.phone("unchecked-")
                replaced = tmp + ".replaced"
                os.makedirs(replaced)
                self.addCleanup(shutil.rmtree, replaced, True)
                with open(os.path.join(tmp, phone_backup.READY), "w") as f:
                    f.write("{}")
                broken = "real, asked = phone._wrong_indexes, []\ndef check(*a):\n    asked.append(1)\n" \
                         f"    if {lasts} or len(asked) < 2:\n        raise sqlite3.OperationalError('out of memory')\n    return real(*a)\n" \
                         "phone._wrong_indexes = check\n"
                said = start(tmp, first="import sqlite3\n" + broken)
                self.assertEqual((said["stopped"], said.get("words")), ("OperationalError", phone.UNCHECKED_SAID) if lasts else (None, None))
                self.assertEqual((os.path.isdir(replaced), os.path.exists(os.path.join(tmp, phone_backup.READY))), (lasts, lasts))

    def test_an_import_that_cant_be_ended_holds_no_other(self):
        """SQLite changes no row that an index it must change lacks. The others end, and that one is said to have."""
        tmp = self.phone("one-")
        with opened(path(tmp)) as db:
            db.execute("INSERT INTO uploads(id, profile_id, created, state) VALUES(1, 1, 0, 'ready')")
            for n in (1, 2, 3):
                db.execute("INSERT INTO jobs(id, profile_id, upload_id, created, state) VALUES(?, 1, 1, 0, 'queued')", (n,))
            root = db.execute("SELECT rootpage FROM sqlite_master WHERE name='jobs_state'").fetchone()[0]
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name='jobs_state'").fetchone()[0]
            db.execute("PRAGMA writable_schema=ON")
            db.execute("UPDATE sqlite_master SET sql=? WHERE name='jobs_state'", (sql + " WHERE id<>2",))
            db.execute("PRAGMA writable_schema=RESET")
            db.execute("REINDEX jobs_state")
            db.execute("PRAGMA writable_schema=ON")
            db.execute("UPDATE sqlite_master SET sql=? WHERE name='jobs_state'", (sql,))
            db.execute("PRAGMA writable_schema=RESET")
            self.assertTrue(root)
            unsound(db)
        note = os.path.join(tmp, "jobs.json")
        then = f"from server import jobs; open({note!r}, 'w').write(json.dumps([jobs.get(db, 1, n)['state'] for n in (1, 2, 3)]))"
        self.assertEqual(start(tmp, then=then), {"stopped": None})
        self.assertEqual([r[0] for r in self.rows(tmp, "SELECT state FROM jobs NOT INDEXED ORDER BY id")], ["failed", "queued", "failed"])
        with open(note) as f:
            self.assertEqual(json.load(f), ["failed"] * 3)

    def test_a_copy_of_todays_before_an_update_of_a_damaged_one(self):
        """Beside the older one, under another name; a sound start clears it by the older one's rule."""
        tmp = key.folder("second-")
        key.older(tmp)
        copy, second = path(tmp, "before-update.db"), path(tmp, "before-update-2.db")
        shutil.copy(path(tmp), copy)
        with opened(path(tmp)) as db:
            unsound(db)
            db.execute("CREATE TABLE todays(x)")
            was = db.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(start(tmp), {"stopped": None})
        have = "SELECT name FROM sqlite_master WHERE name='todays'"
        with opened(copy) as old, opened(second) as new:
            self.assertEqual((old.execute(have).fetchall(), new.execute(have).fetchall()), ([], [("todays",)]))
            self.assertEqual(new.execute("PRAGMA user_version").fetchone()[0], was)
        self.assertEqual(os.stat(second).st_mode & 0o777, 0o600)
        old = time.time() - 31 * 86400
        os.utime(second, (old, old))
        self.assertEqual(start(tmp), {"stopped": None})
        self.assertTrue(os.path.exists(second))   # not while it isn't sound
        with opened(path(tmp)) as db:
            db.execute("PRAGMA writable_schema=ON")
            db.execute("UPDATE sqlite_master SET sql=replace(sql, ?, '') WHERE name='profiles'", (" CHECK(name<>'Olive')",))
            db.execute("PRAGMA writable_schema=RESET")
        self.assertEqual(start(tmp), {"stopped": None})
        self.assertEqual((os.path.exists(second), os.path.exists(copy)), (False, True))

    def test_the_copy_from_before_an_update_stays(self):
        """Whatever its age, and no copy of a damaged database takes its place."""
        for due in (False, True):
            with self.subTest(update_due=due):
                tmp = key.folder("copy-")
                if due:
                    key.older(tmp)
                else:
                    self.assertEqual(start(tmp, then=key.PROFILE), {"stopped": None})
                copy = path(tmp, "before-update.db")
                shutil.copy(path(tmp), copy)
                with opened(copy) as db:
                    db.execute("CREATE TABLE this_one(x)")
                old = time.time() - 31 * 86400
                os.utime(copy, (old, old))
                with opened(path(tmp)) as db:
                    unsound(db)
                self.assertEqual(start(tmp), {"stopped": None})
                with opened(copy) as db:
                    self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE name='this_one'").fetchall(), [("this_one",)])

    def test_a_profile_its_index_lacks_is_one(self):
        tmp = self.phone("holds-")
        with opened(path(tmp)) as db:
            key.unmatched(db, "profiles_uid")
            self.assertIsNone(db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone())
        crypto.keyring.hand_over([A])
        self.addCleanup(crypto.keyring.hand_over, [mode.KEY])
        self.assertTrue(phone._profile_in(path(tmp)))
        self.assertTrue(phone_backup._keys_open(tmp))

    def test_an_import_a_stop_cut_short_is_over(self):
        tmp = self.phone("running-")
        up = os.path.join(tmp, "profiles", "1", "uploads", "1")
        os.makedirs(up)
        with open(os.path.join(up, "x"), "wb") as f:
            f.write(b"made up")
        with opened(path(tmp)) as db:
            db.execute("INSERT INTO uploads(id, profile_id, created, state) VALUES(1, 1, 0, 'ready')")
            db.execute("INSERT INTO jobs(id, profile_id, upload_id, created, state, stage) VALUES(1, 1, 1, 0, 'running', 'parsing')")
            db.execute("INSERT INTO jobs(id, profile_id, upload_id, created, state, stage) VALUES(2, 1, 1, 0, 'running', 'saving')")
            db.execute("INSERT INTO jobs(id, profile_id, upload_id, created, state) VALUES(3, 1, 1, 0, 'preview')")
            key.unmatched(db, "jobs_profile")
            unsound(db)
        review = os.path.join(tmp, "profiles", "1", "previews")
        os.makedirs(review)
        for n in ("2", "3"):
            with open(os.path.join(review, n), "wb") as f:
                f.write(b"made up")
        self.assertEqual(start(tmp), {"stopped": None})
        self.assertEqual(self.rows(tmp, "SELECT id, state FROM jobs NOT INDEXED"), [(1, "failed"), (2, "preview"), (3, "preview")])
        self.assertEqual((os.path.exists(os.path.join(up, "x")), sorted(os.listdir(review))), (True, ["2", "3"]))


class Running(unittest.TestCase):
    """While the app is open."""

    def setUp(self):
        self.pid = adding.new_profile()

    def unsound(self):
        held = mock.patch.object(phone, "_sound", False)   # weakened: the start's own answer, which the tests above make a real one give
        held.start()
        self.addCleanup(held.stop)

    def test_its_said_and_an_undo_waits(self):
        self.assertIsNone(inside("GET", "/api/me").json()["damaged"])
        jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
        adding.ended(self.pid, jid, "preview")
        iid = adding.saved(self.pid, jid)["import_id"]
        self.unsound()
        self.assertEqual(inside("GET", "/api/me").json()["damaged"], phone.TOLD_SAID)
        r = adding.undone(self.pid, iid)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, history.UNSURE))
        self.assertTrue(adding.sealed_files(self.pid))
        phone._sound = True
        self.assertEqual(adding.undone(self.pid, iid).status_code, 200)
        self.assertEqual(adding.sealed_files(self.pid), [])

    def test_an_uploads_files_stay_when_its_import_ends(self):
        jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
        adding.ended(self.pid, jid, "preview")
        self.unsound()
        self.assertEqual(inside("POST", f"/api/profiles/{self.pid}/jobs/{jid}/discard").status_code, 200)
        self.assertEqual(adding.job(self.pid, jid)["state"], "discarded")
        self.assertEqual(len(adding.sealed_files(self.pid)), 1)
        phone._sound = True
        with database() as db:
            uploads.cleanup(db)   # the next sound start's
        self.assertEqual(adding.sealed_files(self.pid), [])

    def test_a_photo_no_entry_seems_to_have_stays(self):
        with database() as db:
            db.execute("INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(?, 'x.img', 'png', 1, 0)", (self.pid,))
            self.unsound()
            for sound, left in ((False, 1), (True, 0)):
                phone._sound = sound
                journal_photos._sweep(db, self.pid)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM journal_photos WHERE profile_id=?", (self.pid,)).fetchone()[0], left)

    def test_a_job_waits_for_the_database(self):
        """One the worker couldn't open the database for is taken up again, and one whose end couldn't be written is ended."""
        real, tries = dbm.connect, []

        def connect():
            if jobs.threading.current_thread() is jobs._thread:
                tries.append(1)
                if len(tries) < 3:
                    raise sqlite3.OperationalError("unable to open database file")
            return real()
        with mock.patch.object(jobs, "AGAIN", 0.05), mock.patch.object(dbm, "connect", connect):   # weakened: SQLite's own error on a full phone
            jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
            self.assertEqual(adding.ended(self.pid, jid, "preview")["state"], "preview")
        self.assertGreaterEqual(len(tries), 3)

    def test_a_job_whose_failure_couldnt_be_kept(self):
        real, tries = jobs._failed, []

        def failed(*a, **k):
            tries.append(1)
            if len(tries) == 1:
                raise sqlite3.OperationalError("database or disk is full")
            return real(*a, **k)
        with mock.patch.object(jobs, "AGAIN", 0.05), mock.patch.object(jobs, "_failed", failed):   # weakened: the real one from its second call on
            jid = adding.sent(self.pid, {"notes.xyz": b"nothing it reads"}).json()["id"]
            self.until(lambda: self.row(jid)[0] == "failed")
        self.assertEqual(self.row(jid)[1], adding.job(self.pid, jid)["message"])
        self.assertNotIn(self.row(jid)[1], (None, jobs.INTERRUPTED, phone_add.FULL_SAID))   # that it reads no such file
        self.assertEqual(adding.sealed_files(self.pid), [])

    def row(self, jid):
        """(its state, its words) as they're kept."""
        with database() as db:
            r = db.execute("SELECT state, message FROM jobs WHERE id=?", (jid,)).fetchone()
            return r[0], crypto.dec(r[1]) if r[1] else None

    def until(self, done):
        end = time.monotonic() + 20
        while not done():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)

    def full(self):
        e = sqlite3.OperationalError("database or disk is full")
        e.sqlite_errorcode = sqlite3.SQLITE_FULL
        return e

    def test_a_phone_too_full_to_keep_that_its_full(self):
        """The reason is said while it waits, as for one that failed, ends it once there's room, and is logged once."""
        for whole in (False, True):   # nothing can be written of the job, not even that it began
            with self.subTest(nothing_written=whole):
                self.setUp()
                real, room, tries = dbm.connect, [], []
                self.addCleanup(room.append, 1)

                class Full:
                    """A connection to a database that takes no more."""
                    def __init__(self, db):
                        self.db = db

                    def __getattr__(self, name):
                        return getattr(self.db, name)

                    def execute(self, sql, *a):
                        if not room and "UPDATE jobs SET" in sql and (whole or "failed" in sql):
                            tries.append(time.monotonic())
                            raise Running.full(None)
                        return self.db.execute(sql, *a)

                def connect():
                    return Full(real()) if jobs.threading.current_thread() is jobs._thread else real()

                def no(*a, **k):
                    raise self.full()
                soon, full = mock.patch.object(jobs, "AGAIN", 0.05), mock.patch.object(dbm, "connect", connect)   # weakened: SQLite's own error on a full phone
                with soon, full, mock.patch.object(jobs, "_read", no), self.assertLogs("sanguity.jobs", logging.ERROR) as log:   # weakened: the same
                    jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
                    self.until(lambda: len(tries) > (3 if whole else 6))
                    self.assertEqual(self.row(jid), ("queued" if whole else "running", None))
                    got = adding.job(self.pid, jid)
                    self.assertEqual((got["state"], got["stage"], got["message"]), ("failed", None, phone_add.FULL_SAID))
                    self.assertEqual([(j["state"], j["message"]) for j in inside("GET", f"/api/profiles/{self.pid}/jobs").json()], [("failed", phone_add.FULL_SAID)])
                    review = inside("GET", f"/api/profiles/{self.pid}/jobs/{jid}/review").json()
                    self.assertEqual((review["state"], review["said"], review["can_add"]), ("failed", phone_add.FULL_SAID, False))
                    r = inside("POST", f"/api/profiles/{self.pid}/jobs/{jid}/discard")
                    self.assertEqual((r.status_code, r.json()["detail"]), (409, "This import failed; start it again."))
                    room.append(1)
                    self.until(lambda: self.row(jid)[0] == "failed")
                    self.assertEqual(self.row(jid)[1], phone_add.FULL_SAID)
                    self.until(lambda: not jobs._held)
                self.assertEqual(len(log.output), 1, log.output)
                self.assertEqual(adding.sealed_files(self.pid), [])

    def test_the_wait_between_tries_grows(self):
        waits, wait = [], 0
        for _ in range(9):
            wait = jobs._longer(wait)
            waits.append(wait)
        self.assertEqual(waits, [5, 10, 20, 40, 80, 160, 300, 300, 300])

    def test_a_database_that_couldnt_be_checked(self):
        """Nothing is deleted by it, but nobody is told of damage. It's checked again when next asked, once a minute at most."""
        jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
        adding.ended(self.pid, jid, "preview")
        iid = adding.saved(self.pid, jid)["import_id"]
        asked, real = [], phone._wrong_indexes

        def check(db, *a):
            asked.append(1)
            if len(asked) < 4:
                raise sqlite3.OperationalError("out of memory")
            return real(db, *a)
        self.addCleanup(setattr, phone, "_sound", True)
        with mock.patch.object(phone, "_wrong_indexes", check), mock.patch.object(phone.log, "error"):   # weakened: a passing error of the check, then the real one
            self.assertFalse(phone.mend_indexes())
            for _ in range(3):
                self.assertFalse(phone.sound())
                self.assertIsNone(inside("GET", "/api/me").json()["damaged"])
            self.assertEqual(len(asked), 1)
            self.assertEqual(adding.undone(self.pid, iid).status_code, 200)
            self.assertEqual(len(adding.sealed_files(self.pid)), 1)   # its files wait for a sound start
            for n in (2, 3, 4):
                phone._asked -= phone.CHECK_AGAIN
                phone.sound()
                self.checked()
                self.assertEqual((len(asked), phone.sound()), (n, n == 4))
        with database() as db:
            uploads.cleanup(db)
        self.assertEqual(adding.sealed_files(self.pid), [])

    def checked(self):
        """Any check begun is over."""
        for t in threading.enumerate():
            if t.name == "sanguity-check":
                t.join(20)
                self.assertFalse(t.is_alive())

    def held_check(self, found=None):
        """The database not checked yet and due to be, its check held until go is set: (go, how many ran at once, those over)."""
        go, now, most, over, real = threading.Event(), [], [], [], phone._wrong_indexes

        def check(db, *a):
            now.append(1)
            most.append(len(now))
            go.wait(10)
            now.pop()
            over.append(1)
            if found:
                raise found
            return real(db, *a)
        self.addCleanup(setattr, phone, "_sound", True)
        for patch in (mock.patch.object(phone, "_wrong_indexes", check), mock.patch.object(phone.log, "error")):   # weakened: the real check, held up
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.checked)
        self.addCleanup(go.set)
        phone._sound, phone._asked = None, time.monotonic() - 2 * phone.CHECK_AGAIN
        return go, most, over

    def test_a_check_asked_again_holds_nobody_up(self):
        """Neither a request nor a transaction: until it answers, the database is one that couldn't be checked."""
        go, _, over = self.held_check()
        late = threading.Timer(3, go.set)   # (so that one that did wait ends)
        late.start()
        self.addCleanup(late.cancel)
        with database() as db, dbm.transaction(db):
            self.assertTrue(jobs._used_elsewhere(db, 0, 0))
        self.assertIsNone(inside("GET", "/api/me").json()["damaged"])
        self.assertEqual(over, [])
        go.set()
        self.checked()
        self.assertTrue(phone.sound())

    def test_checks_dont_overlap_and_a_fault_found_stays(self):
        go, most, over = self.held_check(sqlite3.OperationalError("out of memory"))
        asking = [threading.Thread(target=phone.sound) for _ in range(6)]
        for t in asking:
            t.start()
        self.until(lambda: most)
        time.sleep(0.2)   # for any other that would begin
        phone._sound = False   # found meanwhile
        go.set()
        for t in asking:
            t.join()
        self.checked()
        self.assertEqual((max(most), len(over)), (1, 1))
        self.assertIs(phone._sound, False)
        self.assertEqual(inside("GET", "/api/me").json()["damaged"], phone.TOLD_SAID)

    def test_a_review_that_couldnt_be_put_back_is_kept(self):
        """One passing error at a start: its upload and its review are there for the next start, which puts it back."""
        jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
        adding.ended(self.pid, jid, "preview")

        class Locked:
            def __init__(self, db):
                self.db = db

            def __getattr__(self, name):
                return getattr(self.db, name)

            def execute(self, sql, *a):
                if "SET state='preview'" in sql:
                    raise sqlite3.OperationalError("database is locked")
                return self.db.execute(sql, *a)
        self.addCleanup(jobs._held.clear)
        with database() as db:
            db.execute("UPDATE jobs SET state='queued', stage='saving' WHERE id=?", (jid,))
            with mock.patch.object(jobs.log, "error"):   # weakened: only its line in the test's output
                jobs.recover(Locked(db))
            self.assertEqual(self.row(jid)[0], "queued")
            self.assertEqual((len(adding.sealed_files(self.pid)), os.path.isfile(jobs.preview_path(self.pid, jid))), (1, True))
            self.assertEqual(adding.job(self.pid, jid)["message"], jobs.KEPT_SAID)
            self.assertEqual(inside("GET", f"/api/profiles/{self.pid}/jobs/{jid}/review").json()["said"], jobs.KEPT_SAID)
            r = inside("POST", f"/api/profiles/{self.pid}/jobs/{jid}/discard")
            self.assertEqual((r.status_code, r.json()["detail"]), (409, jobs.KEPT_SAID))
            jobs.recover(db)
        self.assertEqual(adding.job(self.pid, jid)["state"], "preview")
        self.assertTrue(adding.saved(self.pid, jid)["import_id"])

    def test_the_words_of_a_job_thats_gone_go(self):
        self.addCleanup(jobs._held.clear)
        jobs._held[987654] = "made up"
        jobs.run(987654)
        self.assertEqual(jobs._held, {})

    def test_a_job_hasnt_failed_until_thats_saved(self):
        real, seen = jobs._failed, []

        def failed(db, j, *a, **k):
            seen.append(jobs.get(db, self.pid, j["id"])["state"])
            return real(db, j, *a, **k)
        with mock.patch.object(jobs, "_failed", failed):   # weakened: the real one, its job looked at first
            jid = adding.sent(self.pid, {"notes.xyz": b"nothing it reads"}).json()["id"]
            self.assertEqual(adding.ended(self.pid, jid)["state"], "failed")
        self.assertEqual(seen, ["running"])

    def test_a_check_that_meets_a_fault_found_one(self):
        self.addCleanup(setattr, phone, "_sound", True)
        for code, said in ((sqlite3.SQLITE_CORRUPT, phone.TOLD_SAID), (sqlite3.SQLITE_NOTADB, phone.TOLD_SAID), (sqlite3.SQLITE_NOMEM, None), (sqlite3.SQLITE_BUSY, None)):
            e = sqlite3.DatabaseError("no")
            e.sqlite_errorcode = code
            with self.subTest(code), mock.patch.object(phone, "_wrong_indexes", side_effect=e), mock.patch.object(phone.log, "error"):   # weakened: SQLite's own errors
                self.assertFalse(phone.mend_indexes())
                self.assertEqual(inside("GET", "/api/me").json()["damaged"], said)

    def test_a_full_phone_is_said(self):
        full = self.full()
        for stage in ("_read", "_plans"):
            for e in (adding.FULL, full):
                def no(*a, e=e, **k):
                    raise e
                with self.subTest(stage=stage, error=type(e).__name__), mock.patch.object(jobs, stage, no):   # weakened: a full disk's own errors
                    jid = adding.sent(self.pid, {"labs.csv": adding.CSV}).json()["id"]
                    self.assertEqual(adding.ended(self.pid, jid)["message"], phone_add.FULL_SAID)


NY, BERLIN, TOKYO = made.NY, "Europe/Berlin", "Asia/Tokyo"
# an instant, and the time a clock on the wall shows then: in New York (its clocks go back on 1 November 2026) and in Berlin (25 October)
MOMENTS = [("2026-10-25T00:30:00Z", {NY: "2026-10-24T20:30", BERLIN: "2026-10-25T02:30", TOKYO: "2026-10-25T09:30"}),
           ("2026-10-25T01:30:00Z", {NY: "2026-10-24T21:30", BERLIN: "2026-10-25T02:30", TOKYO: "2026-10-25T10:30"}),
           ("2026-11-01T04:30:00Z", {NY: "2026-11-01T00:30", BERLIN: "2026-11-01T05:30", TOKYO: "2026-11-01T13:30"}),
           ("2026-11-02T04:30:00Z", {NY: "2026-11-01T23:30", BERLIN: "2026-11-02T05:30", TOKYO: "2026-11-02T13:30"})]


class Zone(unittest.TestCase):
    """The phone carried from one zone to another while the app is open, as the app says at each return: TZ, then tzset."""

    def setUp(self):
        self.addCleanup(self.carried, os.environ.get("TZ"))
        made.settle("")   # none chosen
        self.pid = adding.new_profile()

    def carried(self, zone):
        os.environ.pop("TZ", None)
        if zone:
            os.environ["TZ"] = zone
        time.tzset()

    def each(self, wall, day=False):
        """wall(an instant) in each zone, one after another and back again, with the summary's own zone another one."""
        for zone in (NY, BERLIN, TOKYO, NY):
            self.carried(zone)
            for t, there in MOMENTS:
                with self.subTest(zone=zone, t=t):
                    self.assertEqual(wall(t), there[zone][:10] if day else there[zone])

    def test_the_zone_itself(self):
        self.each(lambda t: f"{datetime.datetime.fromisoformat(t).astimezone(clock.HERE):%Y-%m-%dT%H:%M}")
        self.carried(NY)
        for fold, utc in ((0, 5), (1, 6)):   # 1:30 twice
            at = datetime.datetime(2026, 11, 1, 1, 30, tzinfo=clock.HERE, fold=fold)
            self.assertEqual(at.astimezone(datetime.timezone.utc).hour, utc)
            self.assertEqual(at.astimezone(datetime.timezone.utc).astimezone(clock.HERE).fold, fold)

    def test_the_ends_of_the_calendar(self):
        """As any other zone: what asks for a day passes such a time over."""
        utc = datetime.timezone.utc
        for zone, at in ((NY, datetime.datetime(1, 1, 1, tzinfo=utc)), (TOKYO, datetime.datetime(9999, 12, 31, 23, tzinfo=utc))):
            self.carried(zone)
            for tz in (clock.HERE, ZoneInfo(zone)):
                with self.subTest(zone=zone, tz=type(tz).__name__), self.assertRaises(OverflowError):
                    at.astimezone(tz)
            self.assertEqual(med_log.phone_doses({"med_doses": [[at.isoformat(), "Fictionamide", "taken"], ["2026-12-01T12:00:00Z", "Fictionamide", "taken"]]}, clock.HERE)[0]["t"][:10], "2026-12-01")

    def test_one_chosen_wins(self):
        self.carried(TOKYO)
        with database() as db:
            self.assertIs(phone.zone(db), clock.HERE)
            made.settle(BERLIN)
            self.assertEqual(str(phone.zone(db)), BERLIN)
            with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
                self.assertIsNone(phone.zone(db))
            self.assertEqual(str(measures.Ctx({"tz": NY}, {}, {"dates": {"timeZone": BERLIN}}).tz), BERLIN)

    def test_doses_a_watch_sent(self):
        watch = {"tz": "Pacific/Auckland", "med_doses": [[t, "Fictionamide", "taken", 1, "tablet", "Watch"] for t, _ in MOMENTS]}
        with mock.patch.object(watch_store, "load", lambda *a: watch), database() as db:   # weakened: what a watch sent, which no route here brings
            nth = {t: n for n, (t, _) in enumerate(MOMENTS)}
            with made.now("2026-11-02T12:00"):   # after the change, so that day's offset is another
                self.each(lambda t: phone_meds._Book(db, self.pid, mode.person_id()).sent[nth[t]]["t"])

    def test_the_supply(self):
        """A dose counts from the day of a count, in the phone's zone: at 23:30 on 1 November in New York it's 2 November in Berlin."""
        made.bring(self.pid, made.listed(made.med("Fictionamide", "2026-01-01")))
        self.assertIsNotNone(made.line(self.pid, "fictionamide", dose={"amount": 1, "unit": "tablet"}))   # As needed
        watch = {"tz": "Pacific/Auckland", "med_doses": [["2026-11-02T04:30:00Z", "Fictionamide", "taken", 1, "tablet", "Watch"]]}
        med = {"key": "fictionamide", "name": "Fictionamide", "spans": [{"from": "2026-01-01", "open": True}], "fills": []}
        own = {"fictionamide": {"med": "fictionamide", "counts": [{"day": "2026-11-02", "amount": 10, "unit": "tablet"}]}}
        with mock.patch.object(watch_store, "load", lambda *a: watch), database() as db:   # weakened: as above
            for zone, left in ((NY, 10), (BERLIN, 9), (NY, 10)):
                self.carried(zone)
                with self.subTest(zone=zone):
                    got = supply.estimate(db, self.pid, datetime.date(2026, 11, 3), meds=[med], own=own)
                    self.assertEqual(got["fictionamide"]["left"], left)

    def test_readings_and_recordings(self):
        auckland = {"tz": "Pacific/Auckland"}
        self.each(lambda t: measures.Ctx(auckland, {}, {}).local(t))
        self.each(lambda t: measures.ecg_block(measures.Ctx({**auckland, "ecg": [{"type": "ecg", "start": t}]}, {}, {}), lambda d: True, None)["rows"][0][0], day=True)
        lst, at = next(iter(manual_items.APP_AT.items()))
        row = [1.0] * at + ["Scale"]
        with database() as db:
            self.each(lambda t: next(iter(manual_items._readings_by_minute({**auckland, lst: [[t, *row[1:]]]}, phone.zone(db))))[1])
            self.each(lambda t: jobs._with_days(None, {**auckland, "exercise": [{"start": t}]}, phone.zone(db))["from"], day=True)

    def test_a_line_of_a_schedule(self):
        with database() as db:
            for zone in (NY, BERLIN, NY, None):
                self.carried(zone)
                self.assertEqual(routes_meds._zone(db, {"id": mode.person_id()}, None), zone or "")

    def test_labs_read_as_the_phone_is_carried_away(self):
        """What's worked out is all of one zone, and is kept as that one's."""
        t = "2026-11-02T04:30:00Z"
        made.bring(self.pid, {"events": [], "details": {}, "labs": [{"name": "Sodium", "unit": "mmol/L", "pts": [[t, 140]]}]})
        real, moved = series._make, []

        def make(*a):
            if not moved:
                moved.append(1)
                self.carried(BERLIN)
            return real(*a)

        def day():
            return series.ready(db, self.pid, None, mode.person_id())[0].points[0].day
        self.carried(NY)
        with database() as db, mock.patch.object(series, "_make", make):   # weakened: the real one, the phone carried off as it begins
            self.assertEqual(day(), "2026-11-02")
            self.carried(NY)
            self.assertEqual(day(), "2026-11-01")

    def test_the_first_zone_is_kept_nowhere(self):
        self.carried(TOKYO)
        doc = {}
        server_settings.take_environment(doc, 0, lambda line: self.fail(line))
        self.assertNotIn("TZ", json.dumps(doc))


SCRAP = crypto.FIELD + "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"   # looks sealed, and opens with no key


class OneRow(unittest.TestCase):
    """One row that can't be read costs itself, and nothing else."""
    KEY = "fictionamide"

    def setUp(self):
        made.settle(NY)
        self.pid = made.simple(("08:00",))
        self.bad = made.line(self.pid, self.KEY, ["20:00"])
        name = phone_meds.ref(self.KEY)
        self.list, self.page = f"/api/profiles/{self.pid}/phone/medications", f"/api/profiles/{self.pid}/phone/medications/{name}"

    def spoil(self, rid, body=SCRAP):
        """body: what's kept of the line: a text as it is, or what of the line is changed."""
        with database() as db, dbm.transaction(db):
            if isinstance(body, dict):
                was = json.loads(crypto.dec(db.execute("SELECT body FROM med_reminders WHERE id=?", (rid,)).fetchone()[0]))
                body = crypto.enc(json.dumps({**was, **body}))
            db.execute("UPDATE med_reminders SET body=? WHERE id=?", (body, rid))
            records._bump(db, self.pid)

    def got(self, path, method="GET", code=200, body=None):
        r = inside(method, path, body)
        self.assertEqual(r.status_code, code)
        return r.json()

    def test_a_line_is_left_out_said_and_removed(self):
        """Whatever is wrong with it. One whose medication can't be read either is on every medication's schedule."""
        whose = [("no key opens it", SCRAP, False), ("cut", crypto.enc("{\"med\": "), False), ("a list", crypto.enc("[]"), False), ("deep", crypto.enc("[" * 100000), False),
                 ("no medication", {"med": None}, False), ("one not listed", {"med": "gonezol", "times": 5}, False)]
        whose += [(str(c), c, True) for c in ({"times": 5}, {"times": [None]}, {"times": ["8:00"]}, {"days": 5}, {"days": ["xx"]}, {"days": [["mo"]]}, {"from": None},
                                             {"from": 5}, {"until": 5}, {"dose": "2"}, {"amounts": ["2"]}, {"amounts": [{"amount": "2"}]},
                                             {"amounts": [{"amount": float("nan")}]}, {"amounts": [{"amount": 1, "unit": ["x"]}]}, {"tz": 5}, {"name": 5})]
        for name, body, known in whose:
            with self.subTest(name):
                self.setUp()
                self.spoil(self.bad, body)
                got, page, sch = self.got(self.list), self.got(self.page), self.got(self.page + "/schedule")
                self.assertEqual([r["name"] for r in got["now"]], ["Fictionamide 10 mg tablet"])
                self.assertEqual(got["damaged"], {"said": phone_meds.DAMAGED[0], "lines": [{"id": self.bad, "key": phone_meds.ref(self.KEY) if known else None}]})
                self.assertEqual((page["damaged"], len(page["schedule"])), (got["damaged"], 1))
                good, bad = sch["lines"]
                self.assertEqual([t["at"] for t in good["times"]], ["08:00"])
                self.assertEqual((bad["id"], bad["state"], bad["can"], bad["times"]), (self.bad, "damaged", ["remove"], []))
                for method, sent in (("PUT", {**good, "start": good["from"]}), ("PATCH", {"on": True})):
                    self.got(f"{self.page}/schedule/{self.bad}", method, 404, sent)
                left = self.got(f"{self.page}/schedule/{self.bad}", "DELETE")
                self.assertEqual([r["id"] for r in left["lines"]], [good["id"]])
                self.assertIsNone(self.got(self.list)["damaged"])
                self.got(f"{self.page}/schedule/{self.bad}", "DELETE", 404)

    def test_the_only_line_of_a_medication_not_listed(self):
        """It's removed under any name, so one there's no medication to open is no dead end."""
        pid, rid = made.profile("Maya"), self.bad
        with database() as db, dbm.transaction(db):
            db.execute("UPDATE med_reminders SET body=?, profile_id=? WHERE id=?", (SCRAP, pid, rid))
        base = f"/api/profiles/{pid}/phone/medications"
        self.assertEqual(self.got(base)["damaged"]["lines"], [{"id": rid, "key": None}])
        self.assertEqual(self.got(f"{base}/unknown/schedule/{rid}", "DELETE")["lines"], [])
        self.assertIsNone(self.got(base)["damaged"])
        self.got(f"{base}/unknown/schedule", code=404)

    def test_a_row_that_only_has_a_damaged_line_says_so(self):
        self.assertNotIn("damaged", self.got(self.list)["now"][0]["schedule_said"])
        self.spoil(self.bad, {"times": 5})
        self.assertTrue(self.got(self.list)["now"][0]["schedule_said"].endswith("; a line is damaged and can't be read"))
        with database() as db:
            db.execute("DELETE FROM med_reminders WHERE profile_id=? AND id<>?", (self.pid, self.bad))
            records._bump(db, self.pid)
        self.assertEqual(self.got(self.list)["now"][0]["schedule_said"], "A line is damaged and can't be read")

    def beside(self):
        """A damaged line, dose, journal entry and supply row beside sound ones of the medication; the sound ones' ids."""
        with database() as db, dbm.transaction(db):
            who = phone.session(db)
            med_supply.put(db, self.pid, who, med_supply.with_settings(None, self.KEY, "Fictionamide", {"usual_days": 30, "remind": False, "off": False}))
        made.dose(self.pid, self.KEY, "2026-12-10T08:00")
        with database() as db, dbm.transaction(db):
            def journal_row(body):
                return db.execute("INSERT INTO journal(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'x', 1)",
                                  (self.pid, body, who["id"])).lastrowid
            entry = journal_row(journal._enc({"kind": "effect", "t": "2026-12-01", "title": "Made up", "med": "Fictionamide 10 mg tablet"}))
            for body in (SCRAP, crypto.enc("[]"), crypto.enc('{"med": ["x"]}')):
                journal_row(body)
                for table in ("med_doses", "med_reminders"):
                    cols = ", ".join(r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[1] not in ("id", "body"))
                    db.execute(f"INSERT INTO {table}(body, {cols}) SELECT ?, {cols} FROM {table} WHERE profile_id=? LIMIT 1", (body, self.pid))
            db.execute("INSERT INTO med_supply(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'x', 1)", (self.pid, SCRAP, who["id"]))
            records._bump(db, self.pid)
        return entry

    def hangs(self, entry):
        """What the sound rows hang on: (each line's, dose's and supply row's medication, the journal entry's)."""
        def of(db, table):
            out = set()
            for r in db.execute(f"SELECT body FROM {table} WHERE profile_id=?", (self.pid,)):
                try:
                    b = json.loads(crypto.dec(r[0]))
                    out |= {b["med"]} if isinstance(b["med"], str) else set()
                except (crypto.KeyError_, TypeError):
                    pass
            return out
        with database() as db:
            return [of(db, t) for t in ("med_reminders", "med_doses", "med_supply")], \
                json.loads(crypto.dec(db.execute("SELECT body FROM journal WHERE id=?", (entry,)).fetchone()[0]))["med"]

    def test_a_medication_is_renamed_beside_damaged_rows(self):
        """What can be read goes with it, and comes back with the undo; what can't stays as it is."""
        entry = self.beside()
        with database() as db:
            event = db.execute("SELECT id FROM events WHERE profile_id=?", (self.pid,)).fetchone()[0]
        was = self.hangs(entry)
        eid = self.got(f"/api/profiles/{self.pid}/edits", "POST", 201, {"event": event, "action": "rename", "title": "Otherol 5 mg"})["id"]
        self.assertEqual(self.hangs(entry), ([{"otherol"}] * 3, "Otherol 5 mg"))
        self.got(f"/api/profiles/{self.pid}/edits/{eid}", "DELETE")
        self.assertEqual(self.hangs(entry), was)

    def test_an_import_renames_one_beside_damaged_rows(self):
        """preview.change's, by the records it sends again; and its undo."""
        entry = self.beside()
        was = self.hangs(entry)
        with database() as db, dbm.transaction(db):
            row = db.execute("SELECT id, body, detail FROM events WHERE profile_id=?", (self.pid,)).fetchone()
            iid = db.execute("INSERT INTO imports(profile_id, at, origin, format) VALUES(?, 2, 'upload', 'csv-labs')", (self.pid,)).lastrowid
            body = {**records._dec(row["body"]), "title": "Otherol 5 mg"}
            n = preview.change(db, self.pid, iid, {}, {"changed": {"events": [1], "rows": {1: [(row["id"], body, records._dec(row["detail"]), None, None)]}}}, {})
            self.assertEqual(n, 1)
        self.assertEqual(self.hangs(entry), ([{"otherol"}] * 3, "Otherol 5 mg"))
        with database() as db:
            self.assertEqual(history.undo(db, self.pid, iid, phone.session(db))["state"], "undone")
        self.assertEqual(self.hangs(entry), was)

    def test_two_are_said_as_two(self):
        self.spoil(self.bad)
        self.spoil(made.line(self.pid, self.KEY, ["21:00"]))
        self.assertEqual(self.got(self.list)["damaged"]["said"], phone_meds.DAMAGED[1].format(n=2))

    def test_another_profiles_line_isnt_removed(self):
        other = made.simple()
        self.spoil(self.bad)
        self.got(f"/api/profiles/{other}/phone/medications/{phone_meds.ref(self.KEY)}/schedule/{self.bad}", "DELETE", 404)
        self.assertIsNone(self.got(f"/api/profiles/{other}/phone/medications")["damaged"])
        self.assertEqual(len(self.got(self.list)["damaged"]["lines"]), 1)

    def test_a_line_from_an_import_with_a_day_there_isnt_stays(self):
        """2026-02-30 is read as it orders, as on the web page."""
        self.spoil(self.bad, {"from": "2026-02-30"})
        self.assertIsNone(self.got(self.list)["damaged"])
        self.assertEqual(len(self.got(self.page)["schedule"]), 2)

    def test_the_databases_own_trouble_is_no_line(self):
        with mock.patch.object(crypto, "dec", side_effect=sqlite3.DatabaseError("no")), database() as db:   # weakened: the trouble is made up
            with self.assertRaises(sqlite3.DatabaseError):
                med_reminders.listing(db, self.pid)

    def test_on_a_server_a_line_is_never_left_out_unsaid(self):
        self.spoil(self.bad)
        with mock.patch.object(config, "PHONE", False), database() as db:   # weakened: config.PHONE is the switch under test, read at call time
            with self.assertRaises(crypto.KeyError_):
                med_reminders.listing(db, self.pid)

    def test_a_setting(self):
        """It's at its default, for all routes, and can be set again."""
        made.profile("Maya")
        for value in (SCRAP, crypto.enc("{"), crypto.enc("[" * 100000), crypto.enc("[[]]"), crypto.enc("{}")):
            with self.subTest(value[:30]):
                made.settle(BERLIN)
                with database() as db, dbm.transaction(db):
                    n = db.execute("UPDATE settings SET value=NULL, sealed=? WHERE key='dates.timeZone'", (value,)).rowcount
                    self.assertEqual(n, 1)
                for path in ("/api/me", self.list, self.page, f"/api/profiles/{self.pid}/phone/labs", f"/api/profiles/{self.pid}/phone/timeline", "/api/phone/reminders"):
                    self.got(path)
                made.settle(BERLIN)
                with database() as db:
                    self.assertEqual(str(phone.zone(db)), BERLIN)
        kept = next(k for k, x in settings.SETTINGS.items() if x.by_profile)
        with database() as db:
            db.execute("INSERT INTO settings(key, user_id, sealed, changed) VALUES(?, ?, ?, 1)", (kept, mode.person_id(), SCRAP))
            self.assertEqual(settings.whole_of(db, kept, mode.person_id()), {})


class LostSettings(unittest.TestCase):
    """A damaged setting that changes how results read is said, with whose it is; any other is at its default unsaid."""

    def keep(self, key_, value, pid=None):
        with database() as db, dbm.transaction(db):
            db.execute("DELETE FROM settings WHERE key=? AND profile_id IS ?", (key_, pid))
            if value is not None:
                db.execute("INSERT INTO settings(key, profile_id, user_id, sealed, changed) VALUES(?, ?, ?, ?, 1)",
                           (key_, pid, None if pid else mode.person_id(), value))
        self.addCleanup(self.drop, key_, pid)

    def drop(self, key_, pid):
        with database() as db:
            db.execute("DELETE FROM settings WHERE key=? AND profile_id IS ?", (key_, pid))

    def damaged(self):
        return inside("GET", "/api/me").json()["damaged"]

    def test_which(self):
        pid = made.profile("Maya")
        self.assertIsNone(self.damaged())
        for k, whose, what in (("units", None, "the units"), ("dates.timeZone", None, "the time zone"), ("ranges.overrides", pid, "your own ranges (Maya)"),
                               ("person.birthDate", pid, "the birth date (Maya)"), ("person.sex", pid, "the sex used for ranges (Maya)")):
            for value in (SCRAP, crypto.enc("{"), crypto.enc("5")):
                with self.subTest(k, value=value[:12]):
                    self.keep(k, value, whose)
                    self.assertEqual(self.damaged(), settings.LOST_SAID[0].format(what))
                    self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/labs").status_code, 200)
            self.drop(k, whose)
        self.assertIsNone(self.damaged())

    def test_two_beside_a_damaged_database(self):
        pid = made.profile("Maya")
        self.keep("units", SCRAP)
        self.keep("person.sex", SCRAP, pid)
        two = settings.LOST_SAID[1].format("the units and the sex used for ranges (Maya)")
        self.assertEqual(self.damaged(), two)
        with mock.patch.object(phone, "_sound", False):   # weakened: the start's own answer, which Start's tests make a real one give
            self.assertEqual(self.damaged(), f"{phone.TOLD_SAID} {two}")

    def test_others_and_sound_ones(self):
        pid = made.profile("Maya")
        self.keep("person.bloodType", SCRAP, pid)
        self.keep("dates.format", SCRAP)
        self.keep("person.birthDate", crypto.enc('"1980-05-06"'), pid)
        self.keep("dates.timeZone", crypto.enc(json.dumps(NY)))
        self.assertIsNone(self.damaged())


class Who(unittest.TestCase):
    def marks(self):
        return {p["id"]: p["made"] for p in inside("GET", "/api/me").json()["profiles"]}

    def test_a_profiles_own_mark(self):
        pid = made.profile("Ben")
        was = self.marks()
        self.assertRegex(was[pid], "^[0-9a-f]{16}$")
        self.assertEqual(len(set(was.values())), len(was))
        with database() as db:
            db.execute("UPDATE profiles SET name='Another name' WHERE id=?", (pid,))
            self.assertEqual(self.marks(), was)
            uid = db.execute("SELECT uid FROM profiles WHERE id=?", (pid,)).fetchone()[0]
            self.assertNotIn(was[pid], uid, "the app is given no profile's uid")
            db.execute("DELETE FROM profiles WHERE id=?", (pid,))
            db.execute("INSERT INTO profiles(id, name, created) VALUES(?, 'Ben', 1)", (pid,))
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (mode.person_id(), pid))
            self.assertNotEqual(self.marks()[pid], was[pid])

    def test_a_server_says_none(self):
        with mock.patch.object(config, "PHONE", False), database() as db:   # weakened: config.PHONE is the switch under test, read at call time
            self.assertTrue(all("made" not in p for p in main._profiles_for(db, mode.person_id())))


class Logged(unittest.TestCase):
    def test_an_error_is_its_kind_and_where_and_no_path(self):
        try:
            try:
                uploads.folder(None, None)
            except TypeError as e:
                raise ValueError(f"/data/user/0/{adding.__file__}: Maya's sodium") from e
        except ValueError:
            record = jobs.log.makeRecord(jobs.log.name, logging.ERROR, __file__, 1, "import job %s", (7,), sys.exc_info())
        self.assertTrue(main.QuietTracebacks().filter(record))
        said = logging.Formatter("%(message)s").format(record)
        self.assertRegex(said, r"^import job 7\n")
        a, b = ValueError(), KeyError()
        a.__context__, b.__context__ = b, a   # a loop, which ends
        self.assertFalse(jobs._full(a))
        for part in ("TypeError", "ValueError", "server/uploads.py:"):
            self.assertIn(part, said)
        for part in ("Maya", "/data/", os.path.dirname(os.path.dirname(os.path.abspath(uploads.__file__))), "/lib/", "tests/", "return ", "def "):
            self.assertNotIn(part, said)


if __name__ == "__main__":
    unittest.main()
