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

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_losses.py
"""
import collections, contextlib, logging, os, random, shutil, sqlite3, tempfile, unittest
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
                            self.assertEqual((me["damaged"], notices), ((phone_damage.PERSON_SAID,) * 2 if not opening else (None, "")))
                        else:
                            self.assertEqual((me["damaged"], notices), (None, phone_more.DAMAGED_SAID if not opening else ""))
                            lacks, said = self.exported(IDS[2])
                            self.assertTrue(said)
                        self.assertEqual(self.exported(IDS[0]), (collections.Counter(), None), "another's is whole")

    def test_a_person_gone_from_the_index_too(self):   # nothing but their access tells
        self.quiet()
        self.back(self.lost_write("profiles", "profiles_uid"))
        before = files()
        for opening in range(2):
            with self.started():
                self.assertEqual(before - files(), set())
                self.assertEqual(self.me()["damaged"], None if opening else phone_damage.PERSON_SAID)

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
                        self.assertEqual((me["user"]["id"], me["damaged"], notices), (whole[0], *(((None, "") if opening else (phone_damage.DAMAGED_SAID,) * 2))))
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
