"""Demo mode's nightly reset (#1176, the demo-mode design §5.6): a thread that makes the demo again (demo.reset) with
its records ending today, so its dates never drift into the past.

It checks every CHECK_SECONDS, the first time at once on start, and resets when due(): the server's clock (clock.now)
is at or after RUN_AT, the demo's records (meta demo_built) don't end today, and a reset hasn't already failed today.
That one rule is both "at 00:05 each night" and "at the first check after a start on a later day", so a start isn't
delayed by the generator: visitors see yesterday's demo for those seconds. A reset that fails is logged and keeps
yesterday's demo whole (it is one transaction); it isn't tried again until the next day (python -m server.manage demo
reset is the way to try at once). Sleeping CHECK_SECONDS at a time, not until 00:05, survives a clock jump, a DST
change and a suspend. Only in demo mode: main.background_workers() lists it there alone, and tick does nothing
outside it. Its log lines carry a date, or what a DemoError says before its first ":" (#1065), never a request, an
address or a path.
"""
import datetime, logging, threading

from . import clock, config, db as dbm, demo

log = logging.getLogger("sanguity.demo")

RUN_AT = datetime.time(0, 5)
CHECK_SECONDS = 300

_failed_on = None   # the day a reset last failed: not tried again until the next
_thread, _stop = None, threading.Event()


def due(now, built, failed_on):
    """Whether to reset at now (a datetime, the server's own zone): at or after RUN_AT, the demo's records not ending
    on now's day (built: meta demo_built, None on an install from before the reset), and no reset failed that day."""
    day = now.date()
    return now.time() >= RUN_AT and built != day.isoformat() and failed_on != day


def tick(db, now):
    """One check: in demo mode, reset the demo when due. Returns "reset", "failed" or None (nothing to do)."""
    global _failed_on
    if not config.DEMO:
        return None
    if not due(now, dbm.meta_get(db, demo.BUILT_META), _failed_on):
        return None
    try:
        demo.reset(db, now.date())
        return "reset"
    except demo.DemoError as e:   # (#1065) only what it says before its first ":": what follows may name a path
        why = str(e).split(":", 1)[0]
    except Exception as e:   # weakened: any other failure keeps yesterday's demo; (#1065) only its type is logged
        why = type(e).__name__
    _failed_on = now.date()
    log.error("demo: the nightly reset failed, yesterday's demo stays until tomorrow's: %s", why)
    return "failed"


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sanguity-demo-reset", daemon=True)
    _thread.start()


def stop(timeout=5):
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout)
    _thread = None


def _loop():
    while not _stop.is_set():
        try:
            db = dbm.connect()   # writable: query_only is only on request connections
            try:
                tick(db, clock.now())
            finally:
                db.close()
        except Exception:   # weakened: the thread keeps checking; what went wrong is logged
            log.exception("demo: the nightly reset's check")
        _stop.wait(CHECK_SECONDS)
