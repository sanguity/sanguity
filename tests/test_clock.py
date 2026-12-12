#!/usr/bin/env python3
"""(#1751, box #90) The server's clock (server/clock.py): the app's now and today, as its dates read them. It's the real
clock, always, unless a test in its own process calls clock.start(instant) (the browser check does, at its fixed run
day): then it starts at that instant and runs on from there. Nothing moves it from outside: no environment variable, no
setting. A sandboxed import's child process keeps the test's clock (sandbox.run hands it on). The places that take
today's date read it: the person's wall clock (settings.local_now), the summary's today, a date's "no later than
today". Fictional data only.

  python3 tests/test_clock.py
"""
import datetime, os, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-clock-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_KEY_FILE=os.path.join(TMP, "data_key"))
sys.path.insert(0, ROOT)

from server import clock, person, sandbox, settings, summary   # noqa: E402

INSTANT = "2026-11-15T12:00:00+00:00"   # a Sunday, at noon UTC: the 15th in every zone from -11 to +11
AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc)
UTC = datetime.timezone.utc


class Clock(unittest.TestCase):
    def tearDown(self):
        clock.start(None)   # (the real clock again for the next test)

    def test_unstarted_it_is_the_real_clock(self):
        self.assertEqual(clock.OFFSET, 0)
        with mock.patch.object(clock._time, "time", return_value=1797000000.5):
            self.assertEqual(clock.time(), 1797000000.5)   # (exactly the real clock's, nothing added)
        self.assertLess(abs((clock.now() - datetime.datetime.now()).total_seconds()), 1)
        self.assertEqual(clock.today(), datetime.date.today())
        # weakened: only the time-zone setting is given; local_now and the clock run as they are
        with mock.patch.object(settings, "effective", return_value={"dates.timeZone": [""]}):
            self.assertLess(abs((settings.local_now(object(), 1) - datetime.datetime.now()).total_seconds()), 1)

    def test_no_environment_variable_moves_it(self):
        with open(os.path.join(ROOT, "server", "clock.py")) as f:
            src = f.read()
        for read in ("import os", "os.environ", "getenv", "settings"):
            self.assertNotIn(read, src.split('"""', 2)[2])   # (its code, after the docstring)
        with mock.patch.dict(os.environ, {"SANGUITY_TEST_NOW": INSTANT, "SANGUITY_NOW": INSTANT}):
            import importlib
            self.assertEqual(importlib.reload(clock).OFFSET, 0)

    def test_started_it_begins_at_the_instant_and_runs_on(self):
        self.assertEqual(clock.offset(INSTANT, real=lambda: 1000.0), AT.timestamp() - 1000.0)
        self.assertEqual(clock.offset(AT, real=lambda: 1000.0), AT.timestamp() - 1000.0)
        clock.start(INSTANT)
        a = clock.now(UTC)
        self.assertLess(abs((a - AT).total_seconds()), 5)
        time.sleep(0.05)
        self.assertGreater(clock.now(UTC), a)   # (it runs: a dose logged after another is later)
        self.assertLess(abs(clock.time() - AT.timestamp()), 5)
        self.assertEqual(clock.today(), datetime.date(2026, 11, 15))
        self.assertEqual(clock.now().date(), datetime.date(2026, 11, 15))   # (the server's own zone, naive)
        clock.start(None)
        self.assertEqual((clock.OFFSET, clock.today()), (0, datetime.date.today()))

    def test_the_app_takes_today_from_it(self):
        clock.start(INSTANT)
        # weakened: only the time-zone setting is given; local_now and the clock run as they are
        with mock.patch.object(settings, "effective", return_value={"dates.timeZone": ["America/New_York"]}):
            ny = settings.local_now(object(), 1)
        self.assertEqual((ny.date(), ny.hour), (datetime.date(2026, 11, 15), 7))   # noon UTC is 7 AM in New York
        # weakened: only the time-zone setting is given; local_now and the clock run as they are
        with mock.patch.object(settings, "effective", return_value={"dates.timeZone": [""]}):
            self.assertEqual(settings.local_now(object(), 1).date(), datetime.date(2026, 11, 15))
        self.assertEqual(summary.today(), datetime.date(2026, 11, 15))
        self.assertEqual(person.check_birth("2026-11-15"), "2026-11-15")
        with self.assertRaises(person.PersonError):   # (the day after its today, though before the real one)
            person.check_birth("2026-11-16")

    def test_a_sandboxed_import_keeps_the_tests_clock(self):
        tests = os.path.dirname(os.path.abspath(__file__))
        # weakened: only a fake job module is preloaded; sandbox.run and its child process run as they are
        with mock.patch.object(sandbox, "PRELOAD", [(tests, "job_fakes")]):
            real = sandbox.run("job_fakes:today")
            clock.start(INSTANT)
            started = sandbox.run("job_fakes:today")
        self.assertEqual(real, [datetime.date.today().isoformat(), False, True])
        self.assertEqual(started, ["2026-11-15", False, True])   # (its "after today" is the test's day, not the real one)

    def test_a_stamp_a_page_compares_with_its_now_is_shown_on_its_clock(self):
        stamp = int(time.time()) - 300   # (a sign-in's last use, five minutes ago on the real clock)
        self.assertIs(clock.shown(stamp), stamp)   # (unstarted: the stamp itself, exactly)
        clock.start(INSTANT)
        self.assertLess(abs((clock.shown(stamp) - clock.time()) - (stamp - time.time())), 1)   # (as far from now on both)
        self.assertEqual(datetime.datetime.fromtimestamp(clock.shown(stamp), UTC).date(), datetime.date(2026, 11, 15))

    def test_latest_and_the_sign_ins_end_go_out_on_the_pages_clock(self):
        import sqlite3
        from server import latest_seen
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript("""CREATE TABLE latest_seen(user_id, profile_id, import_id, at);
                            CREATE TABLE imports(id, profile_id, created_by); CREATE TABLE results(import_id);""")
        real = int(time.time())
        db.execute("INSERT INTO latest_seen VALUES(1, 1, 0, ?)", (real,))
        self.assertEqual(latest_seen.state(db, 1, 1)["seen"]["at"], real)
        clock.start(INSTANT)
        at = latest_seen.state(db, 1, 1)["seen"]["at"]
        self.assertEqual(datetime.datetime.fromtimestamp(at, UTC).date(), datetime.date(2026, 11, 15))   # (looked at "today")
        with open(os.path.join(ROOT, "server", "main.py")) as f:   # (the offline copy's end, www/js/offline.js)
            self.assertIn('"session_ends": clock.shown(', f.read())

    def test_an_instant_without_its_offset_is_refused(self):
        for bad in ("2026-11-15T12:00:00", "2026-11-15", "next Sunday", datetime.datetime(2026, 11, 15, 12),
                    datetime.date(2026, 11, 15), 1797000000):
            with self.assertRaises(ValueError, msg=bad):
                clock.offset(bad)
            with self.assertRaises(ValueError, msg=bad):
                clock.start(bad)
            self.assertEqual(clock.OFFSET, 0)


if __name__ == "__main__":
    unittest.main()
