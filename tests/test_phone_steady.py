#!/usr/bin/env python3
"""What the phone app's engine does when something is wrong, or the phone is elsewhere.

- A database that isn't sound, with an index that can't be made right: nothing is deleted, no second person or setup code is made,
  the documents still follow the data folder, and the person is told (server/phone.py).

- Another time zone: with none chosen in the settings, a day and a time are the phone's own zone at that moment, wherever it was
  when it was last asked, and on both sides of a change of the clocks (server/clock.py HERE).

Fictional data only.

  python3 tests/test_phone_steady.py
"""
import datetime, json, os, shutil, sqlite3, tempfile, time, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_add as adding
import test_phone_key as key
import test_phone_meds as made

from server import clock, config, crypto, db as dbm, history, jobs, journal_photos, manual_items, measures, phone, phone_add, phone_backup, phone_meds   # noqa: E402
from server import routes_meds, series, server_settings, supply, uploads, watch_store   # noqa: E402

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

    def test_accounts_that_cant_be_seen_stop_the_start(self):
        tmp = self.phone("nobody-")
        with opened(path(tmp)) as db:
            unsound(db)
            db.execute("DELETE FROM users")
        said = start(tmp)
        self.assertEqual((said["stopped"], said["words"]), ("DatabaseError", phone.DAMAGED_SAID))
        self.assertEqual(self.rows(tmp, "SELECT 1 FROM users"), [])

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

        def failed(*a):
            tries.append(1)
            if len(tries) == 1:
                raise sqlite3.OperationalError("database or disk is full")
            return real(*a)
        with mock.patch.object(jobs, "AGAIN", 0.05), mock.patch.object(jobs, "_failed", failed):   # weakened: the real one from its second call on
            jid = adding.sent(self.pid, {"notes.xyz": b"nothing it reads"}).json()["id"]
            got = adding.ended(self.pid, jid)
        self.assertEqual((got["state"], got["message"]), ("failed", jobs.INTERRUPTED))
        self.assertEqual(adding.sealed_files(self.pid), [])

    def test_a_full_phone_is_said(self):
        full = sqlite3.OperationalError("database or disk is full")
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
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


if __name__ == "__main__":
    unittest.main()
