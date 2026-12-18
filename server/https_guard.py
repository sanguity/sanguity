"""Built-in HTTPS's listener (#1159; its security review): what nginx does in front of the app everywhere else, for the
port clients reach directly.

  https_app(app)   the app as python -m server serves it on HTTPS_PORT: no forwarded header believed (a client could
                   send any: the peer is the address, and the scheme is the listener's own https), each request's peer
                   kept (server_settings.PeerKept), Limits, and ToBase
  Hsts             (#1177) Strict-Transport-Security on each answer, when HTTPS_HSTS is on (off by default)
  NginxHeaders     (#1587) nginx.conf's security headers on each answer, refusals too, where it sets none of its own
  Limits           nginx.conf's caps per location: the methods a location takes (405) and the most a request may send
                   (413: said by its Content-Length before anything is read, else as the body arrives; it closes the
                   connection, as nginx's does). Under the URL base as without it. The pages and their files take GET
                   and HEAD only, nothing sent. (request body limits) A body of WHOLE or less is read whole before the
                   app sees the request, as nginx reads it (whole_body): one that doesn't all arrive is a plain 400 and
                   never reaches a route; a larger one reaches its route as it arrives, and its client going before it
                   all came is no error.
  ToBase           (#1178) under a URL base, as docker/web.py has nginx do: the base alone and / are sent to <base>/,
                   unless a proxy in front took the base off (it sent X-Forwarded-For or X-Forwarded-Prefix); then
                   (#1518) X-Forwarded-Host, -Proto and -For dropped, so the app never reads one a client sent

tests/test_server_settings.py keeps it to nginx.conf's, route by route (test_b3)."""
import re

from starlette.requests import ClientDisconnect

from . import config, server_settings

KB, MB, GB = 1024, 1024 ** 2, 1024 ** 3
GET = ("GET", "HEAD")
# (path pattern, the methods it takes (None: any), the most a request sends), the first that matches; as nginx.conf
RULES = [
    (re.compile(r"^/api/profiles/\d+/calendar\.ics$"), GET, 1 * KB),
    (re.compile(r"^/api/share/view$"), ("POST",), 1 * KB),
    (re.compile(r"^/api/profiles/\d+/uploads/\d+/files$"), None, 4 * GB),
    (re.compile(r"^/api/profiles/\d+/(journal/photos|insurance/(\d+/(front|back)|read))$"), None, 25 * MB),
    (re.compile(r"^/api/settings/install/ocr/languages/[a-z_]{3,16}\.traineddata$"), ("PUT",), 65 * MB),
    (re.compile(r"^/api/"), None, 64 * KB),
    (re.compile(r"^/connect/return$"), GET, 0),
    (re.compile(r""), GET, 0),   # the pages, styles, scripts, fonts and icons
]


# (request body limits) a body a route takes at most this much of is read whole before the app sees the request, as
# nginx keeps one in memory (nginx.conf's client_body_buffer_size 64k on /api/) and passes the request on once it's all
# here; a larger one (a photo's, a text recognition language's, an upload's) reaches its route as it arrives
WHOLE = 64 * KB


def rule(path):
    base = config.url_base()
    if base and (path == base or path.startswith(base + "/")):
        path = path[len(base):] or "/"
    return next((methods, most) for rx, methods, most in RULES if rx.match(path))


async def _answer(send, status, text):
    """This listener's own refusal. (request body limits) A 400 or 413 closes the connection once it's sent, as nginx's
    do: the rest of the body isn't waited for."""
    body = text.encode()
    close = [(b"connection", b"close")] if status in (400, 413) else []
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"), *close]})
    await send({"type": "http.response.body", "body": body})


async def whole_body(receive):
    """(request body limits; the sharing port's reading, made Limits') The request's whole body, read before the app
    sees the request, as nginx reads it: bytes, or None when it didn't all arrive (its client went, or Limits refused
    it as it came)."""
    parts = []
    while True:
        msg = await receive()
        if msg["type"] != "http.request":
            return None
        parts.append(msg.get("body", b""))
        if not msg.get("more_body", False):
            return b"".join(parts)


def replaying(body, receive):
    """receive, with body as its first message, then the connection's own (its disconnect, when it comes)."""
    first = [{"type": "http.request", "body": body, "more_body": False}]

    async def replay():
        return first.pop() if first else await receive()
    return replay


class Limits:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        methods, most = rule(scope.get("path", "/"))
        if methods and scope["method"] not in methods:
            return await _answer(send, 405, "That method isn't allowed here.")
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > most):
            return await _answer(send, 413, "That's more than this address takes.")
        seen, started, over = 0, False, False

        async def limited():   # a body sent without its length: refused once it passes the most, the app told it's gone
            nonlocal seen, over
            if over:
                return {"type": "http.disconnect"}
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > most:
                    over = True
                    if not started:
                        await _answer(send, 413, "That's more than this address takes.")
                    return {"type": "http.disconnect"}
            return msg
        if most <= WHOLE:   # read whole first, within the most: the app sees the request once its body is all here
            if (body := await whole_body(limited)) is None:
                if not over:   # it didn't all arrive: no route runs, so nothing there fails or is logged as an error
                    await _answer(send, 400, "The request's body didn't all arrive.")
                return
            return await self.app(scope, replaying(body, receive), send)

        async def watched(msg):
            nonlocal started
            if over:   # the 413 is the answer: nothing the app says after it is sent
                return
            started = started or msg["type"] == "http.response.start"
            await send(msg)
        try:
            await self.app(scope, limited, watched)
        except ClientDisconnect:   # its client went before its body all came: no one to answer, and no error
            return
        except Exception:   # weakened: past the 413, what the app raises once told the body's gone isn't an error
            if not over:
                raise


# (#1518) what a client talking straight to this port could claim: dropped before the app sees them (after ToBase looked)
FORWARDED = (b"x-forwarded-host", b"x-forwarded-proto", b"x-forwarded-for")


class ToBase:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        base = config.url_base() if scope["type"] == "http" and scope["method"] in GET else ""
        if base:
            path, headers = scope.get("path", "/"), dict(scope.get("headers") or [])
            proxied = b"x-forwarded-for" in headers or b"x-forwarded-prefix" in headers
            if path == base or (path == "/" and not proxied):
                qs = (scope.get("query_string") or b"").decode("latin-1")
                await send({"type": "http.response.start", "status": 302, "headers": [
                    (b"location", (base + "/" + ("?" + qs if qs else "")).encode("latin-1")), (b"content-length", b"0"),
                    (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]})
                return await send({"type": "http.response.body", "body": b""})
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "headers": [(k, v) for k, v in scope.get("headers") or [] if k.lower() not in FORWARDED]}
        await self.app(scope, receive, send)


class NginxHeaders:
    """(#1587) nginx.conf's headers for the whole server (main.PAGE_HEADERS: no-store, nosniff, framing, the CSP, the
    referrer and robots rules) on every answer of this listener: the pages', an address with nothing there, the host
    guard's and the cross-site check's refusals and this listener's own. One an answer sets itself is kept (a font's
    year in the cache, a document's framing by the app, the API's own set)."""
    # an /api/ answer meant to be framed sets its own CSP and X-Frame-Options: here it'd get the pages' (nginx adds only X-Robots-Tag there)
    def __init__(self, app, headers):
        self.app, self.headers = app, [(k.lower().encode(), v.encode()) for k, v in headers.items()]

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def sent(msg):
            if msg["type"] == "http.response.start":
                have = {k.lower() for k, _ in msg.get("headers", ())}
                msg = {**msg, "headers": [*msg.get("headers", ()), *((k, v) for k, v in self.headers if k not in have)]}
            await send(msg)
        await self.app(scope, receive, sent)


class Hsts:
    """(#1177) HTTPS_HSTS on: Strict-Transport-Security on every answer of this listener, its own refusals too. Only
    here: the plain-http port never sends it (a browser ignores it there), and nginx doesn't either (a reverse proxy in
    front sends its own)."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def sent(msg):
            if msg["type"] == "http.response.start":
                msg = {**msg, "headers": [*msg.get("headers", ()), (b"strict-transport-security", server_settings.HSTS_HEADER.encode())]}
            await send(msg)
        await self.app(scope, receive, sent)


def https_app(app):
    """The app as the HTTPS listener serves it; HTTPS_HSTS read once, as the server starts (a restart setting).
    Hsts and NginxHeaders outside ToBase and Limits, so their redirects and refusals carry them too."""
    from .main import PAGE_HEADERS
    app = NginxHeaders(Limits(ToBase(app)), PAGE_HEADERS)
    return server_settings.PeerKept(Hsts(app) if server_settings.value("HTTPS_HSTS") == "on" else app)
