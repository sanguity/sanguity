"""One rule for a create sent twice (#1206): a double tap on Taken, a double click or Enter pressed again on Save.

The page sends each create (a POST) with a key it makes (util.js api(): X-Sanguity-Once), the same key for the same
request sent again while it's the last change this page made. The server remembers, for KEEP seconds, each one
answered 201 Created, by the sign-in, method, path and key: the same again is answered with that same reply (its
body and headers, X-Sanguity-Repeat: 1 added), and nothing is made twice. One that comes while the first is still
being answered waits for it. Only creates are remembered (201), so a refused one (400, 409) is tried again as sent;
a request without the key, or without a sign-in, is answered as it always was. In phone mode (phone.py) there is no
sign-in to tell apart: every request let through is its one person's, and PHONE stands for theirs. There a create that had
saved something (db.saved) and then failed (main._answered) is remembered too: the same again gets the same answer, look()'s, and
nothing is made twice. One that failed before that is tried again as sent.

A remembered reply is given only to someone let in as the first was: still(request, access) asks again (main.py: the
sign-in, and the role or admin access its route asked for, access()). Where that has ended, the repeat goes to its route
as any request does, which refuses it.

Kept in memory, in this one process (both of its servers, HTTP and HTTPS, share it): a restart forgets them, which
is fine for a key that lives seconds. At most MOST are kept; the oldest go first.
"""
import hashlib, threading, time

import anyio

from starlette.background import BackgroundTask
from starlette.responses import JSONResponse, Response

from . import db as dbm

HEADER = "x-sanguity-once"
KEEP = 600        # seconds a reply is remembered
WAIT = 120        # seconds a repeat waits for the first to be answered, at most
MOST = 2000       # replies kept at most
PHONE = "phone"   # the token of phone mode's one person
MAYBE_SAID = "This may be saved, but it can't be shown now. Look before saving again."
BIGGEST = 1 << 20  # a reply bigger than this isn't kept (a create's reply is the rows it made)

_lock = threading.Lock()
_done = {}        # key -> (until, status, body, raw headers), oldest first
_running = set()  # keys being answered now


def forget():
    """The replies kept so far: with other records under the same ids (phone_backup._forget) they say what isn't in them."""
    with _lock:
        _done.clear()


def _key(request, token):
    once = request.headers.get(HEADER, "")
    if not token or not once or len(once) > 100 or request.method != "POST":
        return None
    return hashlib.sha256("\n".join((token, request.method, request.url.path, once)).encode()).hexdigest()


def _replay(kept):
    _, status, body, headers, _ = kept
    r = Response(content=body, status_code=status)
    r.raw_headers = list(headers) + [(b"x-sanguity-repeat", b"1")]
    return r


def look(full=False, raises=None):
    """(phone mode) The answer where something was saved and it can't be shown, for want of space (full) or not: the app has the
    person look first. raises: the error behind it, a bug, raised once it's sent, as an error's own 500 is, for the log."""
    from . import phone_backup

    async def fails():
        raise raises
    return JSONResponse({"detail": phone_backup.LOOK_SAID if full else MAYBE_SAID}, status_code=500, background=BackgroundTask(fails) if raises else None)


def _keep(key, resp, access):
    if len(resp.body) > BIGGEST:
        return
    with _lock:
        now = time.time()
        for k in [k for k, v in _done.items() if v[0] < now]:
            del _done[k]
        while len(_done) >= MOST:
            del _done[next(iter(_done))]
        _done[key] = (now + KEEP, resp.status_code, resp.body, list(resp.raw_headers), access)


def _fresh(key, now):
    kept = _done.get(key)
    if kept and kept[0] < now:
        _done.pop(key, None)
        kept = None
    return kept


async def handle(request, call_next, token, access, still):
    """call_next(request), or the reply to the same create made before (see above). token: the sign-in's cookie, or PHONE.
    access(request): what an answered request was let in by; still(request, that): whether it holds now (a plain
    function, run in a worker thread: it reads the database)."""
    key = _key(request, token)
    if key is None:
        return await call_next(request)
    began = time.monotonic()
    while True:
        with _lock:
            kept = _fresh(key, time.time())
            if not kept and key not in _running:
                _running.add(key)
                break
        if kept:
            try:
                let_in = await anyio.to_thread.run_sync(still, request, kept[4])
            except Exception as e:   # weakened: a full phone is answered, any other is raised again, now or once its answer is sent
                if dbm.saved.get() is None:
                    raise
                from . import phone_damage   # (phone mode) it was made, though that can't be asked now
                full = await anyio.to_thread.run_sync(phone_damage.full, e)
                return look(bool(full), raises=None if full else e)
            return _replay(kept) if let_in else await call_next(request)
        if time.monotonic() - began > WAIT:   # the first never answered: this one is tried as sent
            return await call_next(request)
        await anyio.sleep(0.05)
    ended = False
    try:
        resp = await call_next(request)
        if resp.status_code == 500 and dbm.saved.get():   # look()'s
            _keep(key, resp, access(request))
        if resp.status_code != 201:
            ended = True
            return resp
        body = b"".join([chunk async for chunk in resp.body_iterator])
        out = Response(content=body, status_code=resp.status_code)
        out.raw_headers = list(resp.raw_headers)
        _keep(key, out, access(request))
        ended = True
        return out
    finally:
        if not ended and dbm.saved.get():   # cancelled, once something was saved
            _keep(key, look(), access(request))
        with _lock:
            _running.discard(key)
