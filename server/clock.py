"""The app's now and today, as its dates read them (#1751): the person's wall clock (settings.local_now), the summary's
today, a date's "no later than today", an export's file name.

Unset, this is the real clock. SANGUITY_TEST_NOW is for tests only: an ISO instant with its offset
(2026-11-15T12:00:00+00:00) the clock starts at as the server starts, running on from there, so the browser check's
"today" is its own fixed day after the demo's end whatever the real date (tests/browser_check.py sets it, and its pages'
clocks to the same time; box #90, a #1751 follow-up). It's read from the environment alone, once, as this module is
imported: never from the settings file or a page, and ignored in the image (SANGUITY_IMAGE_VERSION set), so a real
install never has its dates moved by it. An instant without its offset is refused.

Only dates and wall-clock times read it: what times sessions, sign-ins, rate limits, second steps and jobs (time.time(),
db.now()) keeps the real clock."""
import datetime as _dt
import logging
import os
import time as _time

VAR = "SANGUITY_TEST_NOW"


def offset(environ, real=_time.time):
    """Seconds this clock is ahead of the real one: 0 unless environ sets SANGUITY_TEST_NOW outside the image."""
    v = (environ.get("SANGUITY_TEST_NOW") or "").strip()
    if not v:
        return 0
    if (environ.get("SANGUITY_IMAGE_VERSION") or "").strip():
        logging.getLogger("sanguity").warning("%s is for tests only: ignored in the image", VAR)
        return 0
    try:
        at = _dt.datetime.fromisoformat(v)
    except ValueError:
        at = None
    if at is None or at.tzinfo is None or len(v) <= 10:
        raise ValueError(f"{VAR} must be an instant with its offset, like 2026-11-15T12:00:00+00:00")
    logging.getLogger("sanguity").warning("%s is set (tests only): the app's clock starts at %s", VAR, at.isoformat())
    return at.timestamp() - real()


OFFSET = offset({"SANGUITY_TEST_NOW": os.environ.get("SANGUITY_TEST_NOW"),
                 "SANGUITY_IMAGE_VERSION": os.environ.get("SANGUITY_IMAGE_VERSION")})


def time():
    """Seconds since the epoch, as time.time()."""
    return _time.time() + OFFSET


def now(tz=None):
    """As datetime.now(tz): naive in the server's own zone when tz is None."""
    return _dt.datetime.fromtimestamp(time(), tz)


def today():
    """As date.today(): the server's own zone."""
    return now().date()
