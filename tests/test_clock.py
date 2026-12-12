#!/usr/bin/env python3
"""(#1751) The server's clock (server/clock.py): the app's now and today, as its dates read them. Unset, it's the real
clock. SANGUITY_TEST_NOW (tests only: the browser check sets it to the demo's end) starts it at that instant as the
server starts, and it runs on from there; never in the image (SANGUITY_IMAGE_VERSION set), where it's ignored. The
places that take today's date read it: the person's wall clock (settings.local_now), the summary's today, a date's
"no later than today". Fictional data only.

  python3 tests/test_clock.py
"""
import datetime, importlib, os, sys, tempfile, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-clock-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_KEY_FILE=os.path.join(TMP, "data_key"))
os.environ.pop("SANGUITY_TEST_NOW", None)
os.environ.pop("SANGUITY_IMAGE_VERSION", None)
sys.path.insert(0, ROOT)

from server import clock, person, settings, summary   # noqa: E402

INSTANT = "2026-11-15T12:00:00+00:00"   # a Sunday, at noon UTC: the 15th in every zone from -11 to +11
AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc)
UTC = datetime.timezone.utc


def started(**env):
    """The clock module as a server started with env would have it (its start read once, on import)."""
    with mock.patch.dict(os.environ, env, clear=False):
        for k in ("SANGUITY_TEST_NOW", "SANGUITY_IMAGE_VERSION"):
            if k not in env:
                os.environ.pop(k, None)
        return importlib.reload(clock)


class Clock(unittest.TestCase):
    def tearDown(self):
        started()   # (the real clock again for the next test)

    def test_unset_it_is_the_real_clock(self):
        self.assertEqual(clock.offset({}), 0)
        c = started()
        self.assertLess(abs(c.time() - time.time()), 1)
        self.assertLess(abs((c.now() - datetime.datetime.now()).total_seconds()), 1)
        self.assertEqual(c.today(), datetime.date.today())
        with mock.patch.object(settings, "effective", return_value={"dates.timeZone": [""]}):
            self.assertLess(abs((settings.local_now(object(), 1) - datetime.datetime.now()).total_seconds()), 1)

    def test_set_it_starts_at_the_instant_and_runs_on(self):
        self.assertEqual(clock.offset({"SANGUITY_TEST_NOW": INSTANT}, real=lambda: 1000.0), AT.timestamp() - 1000.0)
        c = started(SANGUITY_TEST_NOW=INSTANT)
        a = c.now(UTC)
        self.assertLess(abs((a - AT).total_seconds()), 5)
        time.sleep(0.05)
        self.assertGreater(c.now(UTC), a)   # (it runs: a dose logged after another is later)
        self.assertLess(abs(c.time() - AT.timestamp()), 5)
        self.assertEqual(c.today(), datetime.date(2026, 11, 15))
        self.assertEqual(c.now().date(), datetime.date(2026, 11, 15))   # (the server's own zone, naive)

    def test_the_app_takes_today_from_it(self):
        started(SANGUITY_TEST_NOW=INSTANT)
        with mock.patch.object(settings, "effective", return_value={"dates.timeZone": ["America/New_York"]}):
            ny = settings.local_now(object(), 1)
        self.assertEqual((ny.date(), ny.hour), (datetime.date(2026, 11, 15), 7))   # noon UTC is 7 AM in New York
        with mock.patch.object(settings, "effective", return_value={"dates.timeZone": [""]}):
            self.assertEqual(settings.local_now(object(), 1).date(), datetime.date(2026, 11, 15))
        self.assertEqual(summary.today(), datetime.date(2026, 11, 15))
        self.assertEqual(person.check_birth("2026-11-15"), "2026-11-15")
        with self.assertRaises(person.PersonError):   # (the day after its today, though before the real one)
            person.check_birth("2026-11-16")

    def test_never_in_the_image(self):
        env = {"SANGUITY_TEST_NOW": INSTANT, "SANGUITY_IMAGE_VERSION": "0.3.7"}
        self.assertEqual(clock.offset(env), 0)
        c = started(**env)
        self.assertEqual(c.today(), datetime.date.today())
        self.assertLess(abs(c.time() - time.time()), 1)

    def test_an_instant_without_its_offset_is_refused(self):
        for bad in ("2026-11-15T12:00:00", "2026-11-15", "next Sunday"):
            with self.assertRaises(ValueError, msg=bad):
                clock.offset({"SANGUITY_TEST_NOW": bad})


if __name__ == "__main__":
    unittest.main()
