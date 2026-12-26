#!/usr/bin/env python3
"""The phone app's engine on a database that lost some of what it had, by whole starts.

- Nothing is deleted by what such a database says (server/phone.py may_clear): a page of a table as it was before a write that
  was lost takes away no file of anyone's, at that start or a later one, and the loss is said; a person who may be missing too,
  once, on whichever screen the app opens.
- Damaged pages of the records stop no start (phone.step), and the way out is open after it: /api/me with every profile there
  is, and each one's export. What stops a start for another reason still does.
- The person whose row is lost is the same one after it, with all that's theirs, and never a second one; it's said once.
- A profile whose membership is lost has its reminders, its schedules and its damaged settings said, as any other.
- Removing a profile deletes nothing before it has worked, and says it where a copy of the database stays. It leaves no row of
  theirs, whatever an index lacks.
- A table is read past its damaged pages: every row on a page that's whole.

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_losses.py
"""
import collections, contextlib, itertools, logging, os, random, shutil, sqlite3, tempfile, unittest
from unittest import mock

import test_phone_more as more   # (first: it points the app at a folder of its own, in phone mode)
import test_phone_mode as mode
from test_phone_key import unmatched
from test_phone_mode import TMP, database, inside

from fastapi.testclient import TestClient   # noqa: E402
from server import (accounts, atrest, config, crypto, db as dbm, docviews, main, med_reminders, phone, phone_backup, phone_damage, phone_meds, phone_more,   # noqa: E402
                    profiles as prof, records, settings, visitprep, watch_store)

NAMES = ("Robin Fairweather", "Olive Marchetti", "Ben Ashgrove")   # fictional
WORDS = ("Robinia", "Marchetti", "Ashgrove")
LOST = ("profiles", "journal_photos", "insurance_plans", "imports")   # the last names an import's watch data
RECORDS = ("events", "results", "series", "journal", "imports", "documents", "memberships")
COPIES = ("before-update.db", "before-update-2.db")


def setUpModule():
    """Three people's records, the engine stopped; what the database was before the third is kept beside it."""
    global KEPT, IDS, EARLIER, WHOLE
    more.setUpModule()
    KEPT, IDS = tempfile.mkdtemp(prefix="sanguity-phone-kept-"), []
    made = more.Made()
    for name, word in zip(NAMES, WORDS):
        more.DB.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(config.DB_PATH, "rb") as f:
            EARLIER = f.read()
        IDS.append(pid := more.rich(name, word))
        (iid,), = more.DB.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (pid,)).fetchall()
        watch_store._write(watch_store.layer_path(pid, iid), {"metrics": []})
    WHOLE = {pid: more.holds(made.opened(made.make(pid)[1])) for pid in IDS}
    more.DB.close()
    mode.tearDownModule()
    for n in ("sanguity.db", "profiles"):
        (shutil.copytree if n == "profiles" else shutil.copy)(os.path.join(TMP, n), os.path.join(KEPT, n))


def tearDownModule():
    shutil.rmtree(KEPT, ignore_errors=True)
    tempfile.tempdir = None
    shutil.rmtree(TMP, ignore_errors=True)


def files():
    top = os.path.join(TMP, "profiles")
    return {os.path.relpath(os.path.join(at, n), top) for at, _, names in os.walk(top) for n in names}


class Whole(unittest.TestCase):
    """Each start is the app's own, on a folder made as it was before."""
    maxDiff = 3000

    def setUp(self):
        with open(os.path.join(KEPT, "sanguity.db"), "rb") as f:
            good = f.read()
        self.size = int.from_bytes(good[16:18], "big")
        self.now, self.was = self.paged(good), self.paged(EARLIER)
        self.back()

    def paged(self, data):
        return [data[i:i + self.size] for i in range(0, len(data), self.size)]

    def back(self, pages=None):
        """The folder as it was kept, its database made of these pages."""
        phone_backup._forget()
        shutil.rmtree(os.path.join(TMP, "profiles"))
        shutil.copytree(os.path.join(KEPT, "profiles"), os.path.join(TMP, "profiles"))
        for n in ("sanguity.db-wal", "sanguity.db-shm", *COPIES):
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(TMP, n))
        with open(config.DB_PATH, "wb") as f:
            f.write(b"".join(pages or self.now))

    @contextlib.contextmanager
    def started(self):
        with TestClient(main.app):
            yield

    def quiet(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def roots(self):
        """{a table's or an index's name: (its table, its first page)}."""
        with contextlib.closing(sqlite3.connect(os.path.join(KEPT, "sanguity.db"))) as db:
            return {n: (t, r) for n, t, r in db.execute("SELECT name, tbl_name, rootpage FROM sqlite_master WHERE rootpage>0")}

    def all_of(self, name):
        """The pages of that table or index."""
        return more.Unread.leads(self, self.roots()[name][1], self.now)

    def lost_write(self, *tables):
        """The pages, each of these tables' as they were before the third person's were written."""
        out = list(self.now)
        for name in tables:
            at = [n - 1 for n in self.all_of(name) if n <= len(self.was) and self.was[n - 1] != self.now[n - 1]]
            self.assertTrue(at, name)
            for n in at:
                out[n] = self.was[n]
        return out

    def me(self):
        r = inside("GET", "/api/me")
        self.assertEqual(r.status_code, 200, r.body[:200])
        return r.json()

    def notices(self):
        with database() as db:
            return " ".join(x["said"] for x in phone_more.notices(db, mode.person_id()))

    def exported(self, pid):
        """(what the export lacks, what it says)."""
        r = inside("POST", f"/api/profiles/{pid}/phone/export")
        self.assertEqual(r.status_code, 200, r.body[:300])
        got = more.holds(more.Made.opened(self, os.path.join(tempfile.gettempdir(), r.json()["path"])))
        return WHOLE[pid] - got, r.json()["said"]

    def clears(self):
        return phone.may_clear()


class NothingDeleted(Whole):
    def stray(self):
        """A file of nobody's."""
        with open(os.path.join(TMP, "profiles", str(IDS[0]), "journal", "nobodys.img"), "wb") as f:
            f.write(b"made up")

    def test_the_control(self):   # on a phone with nothing wrong the start does clear
        self.stray()
        before = files()
        with self.started():
            self.assertTrue(self.clears())
            self.assertEqual((self.me()["damaged"], self.notices()), (None, ""))
        self.assertEqual({os.path.basename(f) for f in before - files()}, {"nobodys.img"})

    def test_a_table_as_it_was_before_a_write(self):
        self.quiet()
        for name in LOST:
            with self.subTest(name):
                self.back(self.lost_write(name))
                self.stray()
                before = files()
                for opening in range(2):   # the first makes the indexes again, and then only what it noted tells
                    with self.started():
                        me, notices = self.me(), self.notices()
                        self.assertEqual(before - files(), set())
                        self.assertFalse(self.clears())
                        self.assertTrue(phone.sound())
                        there = [pid for pid in IDS if name != "profiles" or pid != IDS[2]]
                        self.assertEqual(sorted(p["id"] for p in me["profiles"]), there)
                        if name == "profiles":
                            self.assertEqual((me["damaged"], notices), (phone_damage.DAMAGED_SAID if opening else phone_damage.PERSON_SAID,) * 2)
                        else:
                            self.assertEqual((me["damaged"], notices), (None, phone_more.DAMAGED_SAID))
                            lacks, said = self.exported(IDS[2])
                            self.assertTrue(said)
                        self.assertEqual(self.exported(IDS[0]), (collections.Counter(), None), "another's is whole")

    def test_a_row_that_became_anothers(self):
        """Whose it is, is what's damaged: the index has the right one, the table another. Neither's records are all theirs, or whole, by then."""
        self.quiet()
        self.without("journal", "UPDATE journal SET profile_id=? WHERE id=(SELECT MIN(id) FROM journal WHERE profile_id=?)", IDS[1], IDS[2])
        for opening in range(3):
            with self.started():
                with database() as db:
                    self.assertEqual(phone_damage.noted(db), ({pid: {"journal"} for pid in IDS[1:]}, set()))
                self.assertEqual((self.clears(), self.notices()), (False, phone_damage.DAMAGED_SAID))
                self.assertEqual([self.exported(pid)[1] is None for pid in IDS], [True, False, False])

    def without(self, table, sql, *args):
        """The database with sql done to the table alone: its indexes are as they were."""
        self.back()
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:
            self.assertEqual(db.execute(sql, args).rowcount, 1)
            db.commit()
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(config.DB_PATH, "rb") as f:
            pages = self.paged(f.read())
        for n in {n for name, (of, _) in self.roots().items() if of == table and name != table for n in self.all_of(name)}:
            pages[n - 1] = self.now[n - 1]
        self.back(pages)

    def test_a_loss_thats_no_record_of_theirs(self):
        """The list of files added, beside a journal entry: nothing of theirs is missing, so nobody is told of damage. Nothing is
        cleared by such a database all the same."""
        self.quiet()
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:
            db.execute("INSERT INTO uploads(profile_id, created, state, files, bytes) VALUES(?, 0, 'discarded', 0, 0)", (IDS[2],))
            db.execute("INSERT INTO jobs(profile_id, upload_id, importer, state, created) SELECT ?, MAX(id), 'made-up', 'done', 0 FROM uploads", (IDS[2],))
            db.commit()
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(config.DB_PATH, "rb") as f:
            self.now = self.paged(f.read())
        for table, told in (("jobs", None), ("journal", phone_damage.DAMAGED_SAID)):
            with self.subTest(table):
                self.without(table, f"DELETE FROM {table} WHERE id=(SELECT MIN(id) FROM {table} WHERE profile_id=?)", IDS[2])
                for opening in range(2):
                    with self.started():
                        with database() as db:
                            self.assertEqual(phone_damage.noted(db), ({IDS[2]: {table}}, set()))
                        self.assertEqual((self.clears(), self.notices() or None, self.exported(IDS[2])[1] is None), (False, told, told is None))

    def test_which_losses_are_said(self):
        for tables, others, said in (({1: {"jobs", "latest_seen"}}, {"sessions", "backup_runs"}, False), ({}, {"users"}, True), ({}, {"meta"}, True),
                                     ({1: {"jobs", "imports"}}, set(), True), ({1: {"activity"}}, set(), True), ({1: {"journal_photos"}}, set(), True),
                                     ({}, {"upload_files"}, True), ({}, {"a name of no table"}, True)):
            with self.subTest(tables=tables, others=others):
                self.back()
                with database() as db:
                    tables = {IDS[0]: t for t in tables.values()}
                    phone_damage.begins()
                    self.assertTrue(phone_damage.note(db, phone_damage.Left(tables, False, False, others)))
                    now = bool(phone_damage.met(db))
                    phone_damage.begins()
                    phone_damage.opened(db)
                    self.assertEqual((now, bool(phone_damage.met(db)), bool(phone_damage.others_said())), (said and bool(tables), said and bool(tables), said and bool(others)))
                    self.assertTrue(phone_damage.any_lost(db))
        phone_damage.begins()

    def test_a_person_gone_from_the_index_too(self):   # nothing but their access tells
        self.quiet()
        self.back(self.lost_write("profiles", "profiles_uid"))
        before = files()
        for opening in range(2):
            with self.started():
                self.assertEqual(before - files(), set())
                self.assertEqual(self.me()["damaged"], phone_damage.DAMAGED_SAID if opening else phone_damage.PERSON_SAID)

    def test_its_said_though_the_start_that_found_it_was_stopped(self):
        self.quiet()
        self.back(self.lost_write("profiles"))
        with mock.patch.object(atrest, "load_pepper", side_effect=RuntimeError("stopped")), self.assertRaises(RuntimeError), self.started():   # weakened: a stop after the check
            pass
        with self.started():
            self.assertEqual(self.me()["damaged"], phone_damage.PERSON_SAID)

    def test_the_note_itself_is_lost(self):   # with the page that has it: that is a loss too
        self.quiet()
        with self.started():
            with database() as db:
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(config.DB_PATH, "rb") as f:
            self.was = self.now = self.paged(f.read())
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:
            db.execute("INSERT INTO meta(k, v) VALUES(?, '{}')", (phone_damage.LOST_META,))
            db.commit()
        with open(config.DB_PATH, "rb") as f:
            self.now = self.paged(f.read())
        self.back(self.lost_write("meta"))
        with self.started():
            self.assertEqual(phone_damage.noted(more_db := dbm.connect()), ({}, set()))
            more_db.close()
            self.assertFalse(self.clears())

    def test_a_note_that_cant_be_kept_leaves_the_index_as_it_is(self):   # it's then all that tells
        self.quiet()
        self.back(self.lost_write("journal_photos"))
        before = files()
        with mock.patch.object(phone_damage, "note", return_value=False), self.started():   # weakened: a note there's no room for
            self.assertEqual((before - files(), self.clears(), phone.sound()), (set(), False, False))
        with self.started():
            self.assertEqual((before - files(), self.clears(), phone.sound()), (set(), False, True))
            self.assertTrue(self.exported(IDS[2])[1])

    def test_a_folder_moved_aside_comes_back(self):   # by a deletion that never was: that's no clearing away
        self.quiet()
        self.back(self.lost_write("journal_photos"))
        before = files()
        os.rename(prof.profile_dir(IDS[1]), prof._deleting_dir(IDS[1]))
        with self.started():
            self.assertEqual(before - files(), set())

    def test_a_copy_from_before_an_update_stays(self):
        self.quiet()
        for name in (None, "journal_photos"):
            self.back(self.lost_write(name) if name else None)
            shutil.copy(config.DB_PATH, os.path.join(TMP, COPIES[0]))
            os.utime(os.path.join(TMP, COPIES[0]), (0, 0))
            with self.started():
                self.assertEqual(os.path.exists(os.path.join(TMP, COPIES[0])), name is not None)

    def test_a_backups_own_loss_is_noted_as_its_brought_back(self):   # its indexes are made again there
        self.quiet()
        self.back(self.lost_write("journal_photos"))
        with contextlib.closing(sqlite3.connect(config.DB_PATH, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            self.assertTrue(phone_backup._sound(db))
            self.assertEqual(phone_damage.noted(db)[0], {IDS[2]: {"journal_photos"}})

    def test_on_a_server_nothing_asks(self):
        with mock.patch.object(config, "PHONE", False), mock.patch.object(phone, "_opened", side_effect=AssertionError):   # weakened: a server
            self.assertTrue(phone.may_clear())


class Note(unittest.TestCase):
    def test_one_of_any_shape_says_nothing(self):
        for odd in ("null", "[]", "not json", '{"unsure": [1e999]}', '{"unsure": [-1e999]}', '{"tables": {"1": ["events"]}, "unsure": [1e999]}', '{"unsure": [null]}', '{"tables": {"x": []}}',
                    '{"tables": 5}'):
            with self.subTest(odd), contextlib.closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
                db.execute("INSERT INTO meta VALUES(?, ?)", (phone_damage.LOST_META, odd))
                self.assertEqual(phone_damage.noted(db), ({}, set()))


class Opens(Whole):
    def damaged(self, seed, each, tables):
        """each times for every one of the tables, a page of its or of an index of its damaged one way."""
        chance = random.Random(seed)
        for table in tables:
            pages = sorted(set().union(*(self.all_of(n) for n, (t, _) in self.roots().items() if t == table)))
            for i in range(each):
                n, way = chance.choice(pages), list(more.Unread.WAYS)[i % len(more.Unread.WAYS)]
                bad = more.Unread.WAYS[way](self.now[n - 1], self.now[chance.randrange(1, len(self.now))], 0)
                yield (table, way, n), [*self.now[:n - 1], bad, *self.now[n:]]

    def test_whichever_page_is_damaged(self):
        self.quiet()
        lost, unsaid = 0, []
        for case, pages in self.damaged(2022, 5, RECORDS):
            with self.subTest(case):
                self.back(pages)
                before = files()
                with self.started():
                    me = self.me()
                    self.assertEqual(sorted((p["id"], p["name"], p["role"]) for p in me["profiles"]), [(pid, name, "owner") for pid, name in zip(IDS, NAMES)])
                    for pid in IDS:
                        lacks, said = self.exported(pid)
                        lost += bool(lacks)
                        if lacks and not said:
                            unsaid.append((case, pid))
                    if not phone.sound():
                        self.assertIn(phone.TOLD_SAID, me["damaged"])
                self.assertEqual(before - files(), set())
        self.assertGreater(lost, 10, "the control: these do take records away")
        self.assertEqual(unsaid, [])

    def test_the_side_tables(self):   # what me adds to the profiles
        self.quiet()
        for case, pages in self.damaged(7, 2, ("settings", "passkeys", "calendar_feeds")):
            with self.subTest(case):
                self.back(pages)
                with self.started():
                    me = self.me()
                    self.assertEqual(sorted(p["id"] for p in me["profiles"]), IDS)
                    self.assertTrue(me["damaged"] or phone.sound())
                    self.assertEqual(self.exported(IDS[0])[0] and not self.exported(IDS[0])[1], [] or {})

    def test_a_step_thats_passed_over_is_done_later(self):
        marked = "SELECT COUNT(*) FROM meta WHERE k=?"
        broken = sqlite3.DatabaseError("Robin")
        broken.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
        for e in (broken, crypto.KeyError_("Robin"), ValueError("Robin")):
            self.back()
            with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:
                db.execute("DELETE FROM meta WHERE k=?", (atrest.SEALED_META,))
                db.commit()
            with mock.patch.object(crypto, "field_needs_resealing", side_effect=e), self.assertLogs("sanguity", logging.ERROR) as log, self.started():   # weakened: a value that damage makes unreadable
                self.assertEqual((phone.sound(), self.clears(), self.me()["damaged"]), (False, False, phone.TOLD_SAID))
                with database() as db:
                    self.assertEqual(db.execute(marked, (atrest.SEALED_META,)).fetchone()[0], int(e is not broken))   # (one field that can't be read is passed over in the step)
            said = [x.getMessage() for x in log.records]
            self.assertIn(f"a step of the start was passed over: seal_everything: {type(e).__name__}", said)
            self.assertNotIn("Robin", " ".join(said))
            with self.started(), database() as db:
                self.assertEqual((self.clears(), db.execute(marked, (atrest.SEALED_META,)).fetchone()[0]), (True, 1))

    def test_any_other_error_stops_the_start(self):
        self.quiet()
        for code, words in ((sqlite3.SQLITE_FULL, "database or disk is full"), (sqlite3.SQLITE_BUSY, "database is locked")):
            e = sqlite3.OperationalError(words)
            e.sqlite_errorcode = code
            with mock.patch.object(records, "backfill_key_hashes", side_effect=e), self.assertRaises(sqlite3.OperationalError), self.started():   # weakened: a phone in that state
                pass
        for e in (OSError(28, "No space left on device"), MemoryError(), RuntimeError("made up")):
            with mock.patch.object(atrest, "seal_everything", side_effect=e), self.assertRaises(type(e)), self.started():   # weakened: a phone in that state
                pass

    def test_on_a_server_a_step_stops_it(self):
        def stopped():
            raise ValueError("made up")
        with mock.patch.object(config, "PHONE", False), self.assertRaises(ValueError):   # weakened: a server
            phone.step(stopped)

    def test_a_profile_whose_row_is_lost(self):
        self.quiet()
        self.back(self.lost_write("profiles"))
        with self.started():
            for method, path, body in (("GET", "/phone/profile", None), ("GET", "/phone/timeline", None), ("POST", "/phone/export", None),
                                       ("DELETE", "", {"confirm_name": NAMES[2]})):
                r = inside(method, f"/api/profiles/{IDS[2]}{path}", body)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_damage.NOT_REMOVED_SOME if method == "DELETE" else phone_damage.SOME_SAID, "damaged": True}))
            self.assertEqual(inside("GET", "/api/profiles/999/phone/profile").status_code, 404)

    def test_a_profile_whose_membership_is_lost(self):   # it's theirs all the same, and damage in it is said by its name
        self.quiet()
        with self.started():
            with database() as db:
                db.execute("DELETE FROM memberships WHERE profile_id=?", (IDS[1],))
                db.execute("UPDATE journal SET body='enc:made up' WHERE profile_id=?", (IDS[1],))
                db.commit()
            self.assertEqual([p["name"] for p in self.me()["profiles"]], sorted(NAMES))
            with mock.patch.object(phone_more, "profile", side_effect=crypto.KeyError_("made up")):   # weakened: a route that reads what doesn't open
                r = inside("GET", f"/api/profiles/{IDS[1]}/phone/profile")
            self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_damage.SAID.format(NAMES[1]), "damaged": True}))


    def test_a_value_that_cant_be_used_once_a_loss_was_noted(self):   # a table may have rows that aren't its own by then
        self.quiet()
        for name in (None, "journal_photos"):
            self.back(self.lost_write(name) if name else None)
            with self.started(), mock.patch.object(phone_more, "profile", side_effect=ValueError("made up")):   # weakened: a route that reads such a row
                r = inside("GET", f"/api/profiles/{IDS[0]}/phone/profile")
                self.assertEqual(r.status_code, 409 if name else 500)
                if name:
                    self.assertEqual(r.json(), {"detail": phone_damage.SAID.format(NAMES[0]), "damaged": True})


class Person(Whole):
    """The row of the one person the records are is lost."""
    def nobody(self, index_too=True):
        """The pages with an empty table of accounts, and its index as well or as it was."""
        empty = b"\x0d\0\0\0\0" + self.size.to_bytes(2, "big") + bytes(self.size - 7)
        gone = {self.roots()["users"][1]: empty, **({self.roots()["sqlite_autoindex_users_1"][1]: b"\x0a" + empty[1:]} if index_too else {})}
        return [gone.get(n, page) for n, page in enumerate(self.now, 1)]

    def theirs(self):
        """What's the person's own: their settings, and a question only they see."""
        with database() as db:
            uid = mode.person_id()
            return (uid, [tuple(r) for r in db.execute("SELECT id, username, is_admin, disabled FROM users NOT INDEXED")],
                    settings.stored(db, "user", uid=uid).get("dates.format"),
                    db.execute("SELECT COUNT(*) FROM visit_prep_items WHERE private_to=?", (uid,)).fetchone()[0])

    def own(self):
        """The database, with something of the person's own in it, kept as the one there is now."""
        with self.started(), database() as db:
            uid = mode.person_id()
            with dbm.transaction(db):
                settings.put(db, "dates.format", "dmy", uid=uid, by=uid)
                who = phone.session(db)
                visitprep.add_item(db, IDS[0], who, None, visitprep.check_item(db, IDS[0], uid, {"kind": "question", "text": "A made-up question"}), True)
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(config.DB_PATH, "rb") as f:
            self.now = self.paged(f.read())

    def test_theyre_the_same_one_after_it(self):
        self.quiet()
        self.own()
        self.back()
        with self.started():
            whole = self.theirs()
        self.assertEqual(whole[2:], ("dmy", 1), "the control")
        for index_too in (True, False):
            with self.subTest(index_too=index_too):
                self.back(self.nobody(index_too))
                with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM users NOT INDEXED").fetchone()[0], 0)
                before = files()
                for opening in range(3):
                    with self.started():
                        me, notices = self.me(), self.notices()
                        self.assertEqual((self.theirs(), before - files(), self.clears()), (whole, set(), False))
                        self.assertEqual([p["id"] for p in sorted(me["profiles"], key=lambda p: p["id"])], IDS)
                        self.assertEqual((me["user"]["id"], me["damaged"], notices), (whole[0], *(phone_damage.DAMAGED_SAID,) * 2))
                        for pid in IDS:
                            self.assertEqual(self.exported(pid)[0], collections.Counter())

    def test_its_said_though_the_start_that_found_it_was_stopped(self):
        self.quiet()
        self.back(self.nobody())
        with mock.patch.object(accounts, "create", side_effect=RuntimeError("stopped")), self.assertRaises(RuntimeError), self.started():   # weakened: a stop before they're back
            pass
        with self.started():
            self.assertEqual((self.me()["damaged"], self.clears()), (phone_damage.DAMAGED_SAID, False))

    def test_a_second_fault_leaves_the_name_taken(self):   # by the index, which isn't made again beside a fault in a table
        self.quiet()
        pages = self.nobody(index_too=False)
        pages[max(self.all_of("journal")) - 1] = b"\xff" * self.size
        for _ in range(2):
            self.back(pages)
            with self.assertRaises(sqlite3.DatabaseError) as e, self.started():
                pass
            self.assertEqual(str(e.exception), phone.DAMAGED_SAID)

    def test_a_loss_that_cant_be_noted_makes_nobody(self):   # with them back, nothing would say that anything was lost
        self.quiet()
        self.back(self.nobody())
        with mock.patch.object(phone_damage, "note", return_value=False), self.assertRaises(sqlite3.DatabaseError), self.started():   # weakened: a note there's no room for
            pass
        with database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users NOT INDEXED").fetchone()[0], 0)

    def test_nobody_is_made_where_records_name_someone_unknown(self):
        self.quiet()
        for named in (True, False):
            with self.subTest(named=named):
                self.back(self.nobody())
                with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:   # no profile, and no note of who the person is
                    db.execute("DELETE FROM meta WHERE k=?", (phone.PERSON_META,))
                    db.execute("DELETE FROM profiles")
                    for table in {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} - {"meta", "profiles", "users"}:
                        if not table.startswith("sqlite_") and not (named and table == "memberships"):
                            db.execute(f'DELETE FROM "{table}"')
                    db.commit()
                with (self.assertRaises(sqlite3.DatabaseError) if named else contextlib.nullcontext()), self.started():
                    self.assertFalse(named)
                with database() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM users NOT INDEXED").fetchone()[0], 0 if named else 1)


class NoMembership(Whole):
    def test_they_have_what_any_other_has(self):
        def said():
            with database() as db:
                r = inside("GET", "/api/phone/reminders").json()
                return {x["profile"] for x in r["reminders"]} - {None}, phone_more._doses_go_on(db, mode.person_id()), settings.lost_said(db, mode.person_id())
        self.quiet()
        with self.started():
            with database() as db:   # the one whose doses go on, and with a setting that can't be read
                own = next(m["key"] for m in phone_meds._Book(db, IDS[1], mode.person_id()).meds if m["key"].startswith("own:"))
                med_reminders.add(db, IDS[1], phone.session(db), {"text": "made up", "med": own, "from": "2026-01-05", "times": ["08:00"]})
                db.execute("UPDATE settings SET sealed='enc:made up' WHERE key='person.sex' AND profile_id=?", (IDS[1],))
            whole = said()
            self.assertEqual((whole[:2], NAMES[1] in whole[2]), (({IDS[1]}, True), True), "the control")
            with database() as db:
                db.execute("DELETE FROM memberships WHERE profile_id=?", (IDS[1],))
            self.assertEqual(said(), whole)

    def test_their_saved_views_stay_as_anothers_are_saved_or_go(self):
        view, less = (docviews.check([{"name": n, "q": "made up"}]) for n in ("Letters", "Scans"))
        with self.started():
            with database() as db:
                with dbm.transaction(db):
                    for pid in IDS:
                        docviews.save(db, pid, mode.person_id(), view)
                uids = [db.execute("SELECT uid FROM profiles WHERE id=?", (pid,)).fetchone()[0] for pid in IDS]
                db.execute("DELETE FROM memberships WHERE profile_id=?", (IDS[1],))
                with dbm.transaction(db):
                    docviews.save(db, IDS[0], mode.person_id(), less)
                self.assertEqual(settings.whole_of(db, docviews.KEY, mode.person_id()), {u: less if u == uids[0] else view for u in uids})
            self.assertTrue(self.clears(), "nothing says that anything was lost")
            self.assertEqual(inside("DELETE", f"/api/profiles/{IDS[2]}", {"confirm_name": NAMES[2]}).status_code, 200)
            with database() as db:
                self.assertEqual(settings.whole_of(db, docviews.KEY, mode.person_id()), {uids[0]: less, uids[1]: view})


class PastDamage(unittest.TestCase):
    """A table read past pages that were written over (phone_damage.Reader): every row on a page that's whole, once and in order."""
    NUMBERS = {   # the rows' numbers
        "dense": lambda chance: range(1, 1201),
        "gaps": lambda chance: list(itertools.accumulate(chance.randint(1, 50) for _ in range(1200))),
        "a gap of a million": lambda chance: [*range(-40, 560), *range(1_000_560, 1_001_160)]}
    PATTERNS = {   # which of so many pages, in order, are damaged
        "one": lambda n: [n // 2], "each side of a whole one": lambda n: [n // 2 - 1, n // 2 + 1], "two neighbours": lambda n: [n // 2, n // 2 + 1],
        "the first": lambda n: [0], "the last": lambda n: [n - 1], "the first and the last": lambda n: [0, n - 1],
        "every second": lambda n: range(0, n, 2), "every other second": lambda n: range(1, n, 2), "every third": lambda n: range(0, n, 3),
        "runs of ten": lambda n: [i for i in range(n) if i // 10 % 2], "all but one": lambda n: [i for i in range(n) if i != n // 3]}

    def made(self, ids, long=lambda i: 300, size=1024):
        """A database whose table t has these rows, about three in a page: its path."""
        path = os.path.join(folder := tempfile.mkdtemp(prefix="sanguity-phone-past-"), "a.db")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute(f"PRAGMA page_size={size}")
            db.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v)")
            db.executemany("INSERT INTO t VALUES(?,?)", ((i, f"{i} ".ljust(long(i), "x")) for i in ids))
            db.commit()
        return path

    def tree(self, path):
        """(a page's size, its root, {each inner page of the table's: those it leads to}, [(a leaf, its rows' numbers)] in order)."""
        def number(p, at):   # SQLite's, of 1 to 9 bytes: (it, where it ends)
            n = 0
            for i in range(8):
                n = n << 7 | p[at + i] & 127
                if p[at + i] < 128:
                    return n, at + i + 1
            n = n << 8 | p[at + 8]
            return n - (n >> 63 << 64), at + 9

        def walk(n):
            p = pages[n - 1]
            if p[0] == 5:
                inner[n] = more.below(p)
                for x in inner[n]:
                    walk(x)
            else:
                cells = [int.from_bytes(p[8 + 2 * i:10 + 2 * i], "big") for i in range(int.from_bytes(p[3:5], "big"))]
                leaves.append((n, [number(p, number(p, c)[1])[0] for c in cells]))
        with contextlib.closing(sqlite3.connect(path)) as db, open(path, "rb") as f:
            (size,), (root,) = db.execute("PRAGMA page_size").fetchone(), db.execute("SELECT rootpage FROM sqlite_master WHERE name='t'").fetchone()
            data = f.read()
        pages, inner, leaves = [data[i:i + size] for i in range(0, len(data), size)], {}, []
        walk(root)
        return size, root, inner, leaves

    def damage(self, path, size, pages, with_=b"\xa5"):
        with open(path, "r+b") as f:
            for n in pages:
                f.seek((n - 1) * size)
                f.write(with_ * size)

    def read(self, path):
        """(the numbers of the rows read, the reader), each row being what was kept under the number the reader says."""
        with contextlib.closing(sqlite3.connect(path)) as db:
            read, out = phone_damage.Reader(db), []
            for i, v in read.rows("t", "id, v"):
                self.assertEqual((read.at, v.split()[0]), (i, str(i)))
                out.append(i)
        return out, read

    def test_every_row_on_a_whole_page(self):
        for numbers, ids in self.NUMBERS.items():
            path = self.made(ids := list(ids(random.Random(2026))))
            size, _, inner, leaves = self.tree(path)
            self.assertEqual([i for _, on in leaves for i in on], ids)
            self.assertGreater(len(inner), 2, "pages that lead to others that do")
            for pattern, which in self.PATTERNS.items():
                for with_ in (b"\xa5", b"\0"):
                    with self.subTest(numbers=numbers, pattern=pattern, with_=with_):
                        bad = {leaves[i][0] for i in which(len(leaves))}
                        shutil.copy(path, path + "2")
                        self.damage(path + "2", size, bad, with_)
                        got, read = self.read(path + "2")
                        self.assertEqual(got, [i for n, on in leaves if n not in bad for i in on])
                        self.assertEqual(read.hurt, {"t"})
            self.assertEqual((self.read(path)[0], self.read(path)[1].hurt), (ids, set()), "the control: nothing damaged")

    def test_a_page_that_leads_to_others(self):
        """What it led to is lost with it, and no more; with the table's first page all is."""
        path = self.made(range(1, 1201))
        size, root, inner, leaves = self.tree(path)
        for n in inner:
            with self.subTest(n=n, root=n == root):
                shutil.copy(path, path + "2")
                self.damage(path + "2", size, [n])
                got, read = self.read(path + "2")
                self.assertEqual(got, [i for x, on in leaves if n != root and x not in inner[n] for i in on])
                self.assertEqual(read.hurt, {"t"})

    def test_a_value_that_goes_on_in_a_damaged_page(self):
        """Only the rows it's of are lost, though others are among them on the same page."""
        path = self.made(ids := list(range(3, 900, 7)), lambda i: 1900 if i % 3 else 60)
        size, _, inner, leaves = self.tree(path)
        with open(path, "rb") as f:
            data = f.read()
        mine, bad, lost = {*inner, *(n for n, _ in leaves)}, set(), set()
        for i in [i for i in ids if i % 3][::2]:   # each second of the long ones: the page its value goes on in
            leaf = next(n for n, on in leaves if i in on)
            at = data.index(f"{i} xxx".encode(), (leaf - 1) * size, leaf * size)
            while data[at:at + 1] in b"0123456789 x" and at < leaf * size:   # (its end, on the leaf, has the next page's number)
                at += 1
            bad.add(int.from_bytes(data[at:at + 4], "big"))
            lost.add(i)
        self.assertFalse(bad & mine)
        self.damage(path, size, bad)
        got, read = self.read(path)
        self.assertEqual((got, read.hurt), ([i for i in ids if i not in lost], {"t"}))

    def test_what_the_log_has(self):
        """Pages that only the write-ahead log has yet, one that leads to others among them."""
        path = self.made(range(1, 601))
        with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            db.execute("PRAGMA wal_autocheckpoint=0")
            size, _, _, leaves = self.tree(path)
            with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as other:   # (the file's own are damaged behind it)
                other.execute("BEGIN")
                other.executemany("INSERT INTO t VALUES(?,?)", ((i, f"{i} ".ljust(300, "x")) for i in range(5000, 9000, 7)))
                other.execute("DELETE FROM t WHERE id BETWEEN 100 AND 130")
                other.execute("COMMIT")
            now = {r[0] for r in db.execute("SELECT id FROM t")}
            with open(path + "-wal", "rb") as f:
                f.seek(32)
                logged = set()
                while head := f.read(24):
                    logged.add(int.from_bytes(head[:4], "big"))
                    f.seek(size, 1)
            bad = {n for n, _ in leaves[1:-1:2]} - logged
            self.assertGreater(len(bad), 50)
            self.damage(path, size, bad)
            got, _ = self.read(path)
            self.assertEqual(got, sorted(now - {i for n, on in leaves if n in bad for i in on}))

    PARTLY = {   # 512 bytes of junk (by the seed) at each eighth of a page: the fewest rows of 1200 that may be read, as many as were before
        ("dense", 2): (1139, 1190, 1177, 1184, 1191, 1184, 1176, 1191), ("dense", 4): (1139, 1184, 1191, 1185, 1190, 1191, 1176, 1184),
        ("gaps", 3): (1141, 1189, 1191, 1189, 1189, 1191, 1177, 1185), ("gaps", 9): (1141, 1189, 1180, 1185, 1163, 1191, 596, 1191)}

    def test_a_page_damaged_in_part(self):
        """What's left of it can give a row any number: the pages after it are read all the same."""
        for (numbers, seed), fewest in self.PARTLY.items():
            ids, chance = list(self.NUMBERS[numbers](random.Random(2026))), random.Random(seed)
            path = self.made(ids, lambda i: 60, 4096)
            size, _, _, leaves = self.tree(path)
            bad, its = leaves[len(leaves) // 2]
            for n, least in enumerate(fewest):
                with self.subTest(numbers=numbers, seed=seed, n=n), contextlib.closing(sqlite3.connect(path + "2")) as db:
                    shutil.copy(path, path + "2")
                    with open(path + "2", "r+b") as f:
                        f.seek((bad - 1) * size + n * 512)
                        f.write(chance.randbytes(512))
                    read = phone_damage.Reader(db)
                    got = [(read.at, i, v) for i, v in read.rows("t", "id, v")]
                    at = [a for a, _, _ in got]
                    self.assertEqual((at, read.hurt), (sorted(set(at)), {"t"}))
                    right = {i for _, i, v in got if v == f"{i} ".ljust(60, "x")}
                    self.assertEqual({*ids} - {*its} - right, set(), "every row on the others")
                    self.assertGreaterEqual(len(right), least)

    def test_where_a_page_begins_beside_one_that_isnt_there(self):
        """The number that a page's place is lost beside still says where the next begins."""
        path = self.made(ids := list(self.NUMBERS["gaps"](random.Random(2026))))
        size, root, inner, leaves = self.tree(path)
        whole = phone_damage._begins(db := sqlite3.connect(path), "t", phone_backup.Room())
        db.close()
        with open(path, "r+b") as f:
            lost = set()
            for n in inner:
                if n != root:
                    for at, x in list(enumerate(inner[n][:-1]))[::2]:   # (the last has its place elsewhere)
                        f.seek((n - 1) * size + 12 + 2 * at)
                        cell = int.from_bytes(f.read(2), "big")
                        f.seek((n - 1) * size + cell)
                        f.write(b"\x7f\xff\xff\xff")
                        lost.add(x)
        with contextlib.closing(sqlite3.connect(path)) as db:
            self.assertEqual(phone_damage._begins(db, "t", phone_backup.Room()), whole)
        gone = {i for n, on in leaves if n in lost for i in on}
        self.assertGreater(len(gone), 500)
        self.assertEqual(self.read(path)[0], [i for i in ids if i not in gone])

    def test_a_page_made_to_say_it_leads_to_very_many(self):
        """No more are looked at than a page can hold, and it can be stopped at each page."""
        path = self.made(range(1, 1201))
        size, root, _, _ = self.tree(path)
        with open(path, "r+b") as f:
            f.seek((root - 1) * size)
            f.write(b"\x05\0\0\xff\xff" + random.Random(1).randbytes(size - 5))
        with contextlib.closing(sqlite3.connect(path)) as db:
            begins = phone_damage._begins(db, "t", phone_backup.Room())
            self.assertTrue(0 < len(begins) <= (size - 12) // 6, len(begins))
            self.assertRaises(phone_damage.Stopped, phone_damage._begins, db, "t", phone_backup.Room(), lambda: True)

    def test_a_row_whose_length_is_damaged(self):
        """SQLite can say of it that there's no memory: with some that's damage, and every other row is read."""
        path = self.made(ids := list(self.NUMBERS["gaps"](random.Random(2026))), lambda i: 60, 4096)
        size, _, _, leaves = self.tree(path)
        n, on = leaves[len(leaves) // 2]
        with open(path, "r+b") as f:
            f.seek((n - 1) * size + 8 + 2 * 30)
            f.seek((n - 1) * size + int.from_bytes(f.read(2), "big"))
            f.write(b"\xff" * 19)   # its length, its number and the start of how long its header is: SQLite 3.40 says it then
        got, read = self.read(path)
        self.assertEqual((got, read.hurt), ([i for i in ids if i != on[30]], {"t"}))

    def test_no_memory(self):
        """Where there's none for as much as the database has, that's the phone's state, and raised; else it's the rows'."""
        path, real = self.made(range(1, 301)), phone_damage.Reader._next

        def no(read, table, what, *a):
            if what != "rowid":
                raise MemoryError
            return real(read, table, what, *a)
        with contextlib.closing(sqlite3.connect(path)) as db, mock.patch.object(phone_damage.Reader, "_next", no):   # weakened: SQLite's answer for each row
            read = phone_damage.Reader(db)
            self.assertEqual((list(read.rows("t")), read.hurt), ([], {"t"}))
            read = phone_damage.Reader(db)
            read.size = 1 << 62   # more than there is anywhere
            self.assertRaises(MemoryError, list, read.rows("t"))
            self.assertEqual(read.hurt, set())

    def test_it_ends(self):
        """With every page damaged each is tried about once; and it can be stopped there."""
        path = self.made(range(1, 6001))
        size, _, _, leaves = self.tree(path)
        self.damage(path, size, [n for n, _ in leaves])
        with contextlib.closing(sqlite3.connect(path)) as db:
            asked, looks = [], []
            db.set_trace_callback(asked.append)
            read = phone_damage.Reader(db)
            self.assertEqual((list(read.rows("t")), read.hurt), ([], {"t"}))
            self.assertLess(len(asked), len(leaves) + 100)
            read = phone_damage.Reader(db, lambda: looks.append(1) or len(looks) > 50)
            self.assertRaises(phone_damage.Stopped, list, read.rows("t"))
            self.assertEqual(len(looks), 51)


class Removing(Whole):
    def copies(self):
        return [os.path.exists(os.path.join(TMP, n)) for n in COPIES]

    def with_copies(self, pages=None):
        self.back(pages)
        for n in COPIES:
            shutil.copy(os.path.join(KEPT, "sanguity.db"), os.path.join(TMP, n))

    def remove(self, n):
        return inside("DELETE", f"/api/profiles/{IDS[n]}", {"confirm_name": NAMES[n]})

    def marked(self):
        with database() as db:
            return dbm.meta_get(db, phone_damage.COPIES_META)

    def test_on_a_sound_phone_they_go(self):
        self.with_copies()
        with self.started():
            r = self.remove(1)
            self.assertEqual((r.status_code, r.json()["said"], self.copies(), self.marked()), (200, None, [False, False], None))

    def test_with_a_loss_they_stay_and_its_said(self):
        self.quiet()
        self.with_copies(self.lost_write("journal_photos"))
        view = [{"name": "Letters", "q": "made up"}]
        with self.started():
            with database() as db, dbm.transaction(db):
                for pid in IDS[:2]:
                    docviews.save(db, pid, mode.person_id(), view)
                kept = db.execute("SELECT uid FROM profiles WHERE id=?", (IDS[0],)).fetchone()[0]
            r = self.remove(1)
            with database() as db:
                self.assertEqual(list(settings.whole_of(db, docviews.KEY, mode.person_id())), [kept], "their own saved views go, no other's")
            self.assertEqual((r.status_code, r.json()["said"]), (200, phone_damage.COPY_SAID.format(NAMES[1])))
            self.assertEqual(sorted(p["id"] for p in self.me()["profiles"]), [IDS[0], IDS[2]])
        with self.started():
            self.assertEqual(self.copies(), [True, True])
        self.back(self.lost_write("journal_photos"))
        with self.started():
            self.assertIsNone(self.remove(1).json()["said"], "with no copy there's nothing to say")

    def test_the_first_later_start_that_may_does_it(self):
        self.with_copies()
        with self.started():
            with mock.patch.object(phone, "_sound", False):   # weakened: the start's own answer, which the tests above make a real one give
                self.assertEqual(self.remove(1).json()["said"], phone_damage.COPY_SAID.format(NAMES[1]))
            self.assertEqual((self.copies(), self.marked()), ([True, True], "1"))
        with self.started():
            self.assertEqual((self.copies(), self.marked()), ([False, False], None))

    def test_one_that_fails_has_deleted_nothing(self):
        self.quiet()
        pages = list(self.now)
        for n in self.all_of("events_profile"):
            pages[n - 1] = b"\xa5" * self.size
        self.with_copies(pages)
        before = files()
        with self.started():
            r = self.remove(1)
            self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_damage.NOT_REMOVED_SAID.format(NAMES[1]), "damaged": True}))
            self.assertEqual((self.copies(), before - files(), self.marked()), ([True, True], set(), None))
            self.assertEqual(sorted(p["id"] for p in self.me()["profiles"]), IDS)

    def test_no_row_stays_where_an_index_lacks_it(self):   # one that went wrong since the start, which makes them again
        self.quiet()
        rows = "SELECT COUNT(*) FROM journal NOT INDEXED WHERE profile_id=?"
        for lacks in (False, True):
            self.back()
            with self.started():
                with database() as db:
                    self.assertGreater(db.execute(rows, (IDS[1],)).fetchone()[0], 0)
                    if lacks:
                        unmatched(db, "journal_profile")
                        self.assertEqual(db.execute("SELECT COUNT(*) FROM journal INDEXED BY journal_profile WHERE profile_id=?", (IDS[1],)).fetchone()[0], 0)
                r = self.remove(1)
                with database() as db:
                    there = db.execute(rows, (IDS[1],)).fetchone()[0], len(self.me()["profiles"])
                if r.status_code == 200:
                    self.assertEqual(there, (0, 2))
                else:   # SQLite may say itself that the index is wrong: then nothing went, and it's said
                    self.assertTrue(lacks)
                    self.assertEqual((r.status_code, r.json()["detail"], there[1]), (409, phone_damage.NOT_REMOVED_SAID.format(NAMES[1]), 3))
                    self.assertGreater(there[0], 0)

    def test_what_fails_after_it_doesnt_deny_it(self):
        self.with_copies()
        broken = sqlite3.DatabaseError("made up")
        broken.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
        with self.started(), mock.patch.object(main.activity, "log", side_effect=broken):   # weakened: a damaged page of the log's table
            self.assertEqual(self.remove(1).status_code, 200)
            self.assertEqual(sorted(p["id"] for p in self.me()["profiles"]), [IDS[0], IDS[2]])


if __name__ == "__main__":
    unittest.main()
