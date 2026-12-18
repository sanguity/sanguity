"""The sharing port's listener (#1339, docs/superpowers/specs/2026-12-11-sharing-port-design.md 5.3): the app as
python -m server serves it on SHARING_PORT, for the internet. Outermost first:

  Peer          the client address is the connection's, unless it's one of SHARING_TRUSTED_PROXIES; then the last
                address in X-Forwarded-For that isn't (as uvicorn's ProxyHeadersMiddleware reads it). Then every
                X-Forwarded-* and Forwarded header is dropped, so nothing behind reads one a client wrote.
  Hsts          with SHARING_TLS=builtin and HTTPS_HSTS on, as built-in HTTPS (https_guard.Hsts)
  NginxHeaders  nginx.conf's headers on every answer, its refusals too (https_guard.NginxHeaders, main.PAGE_HEADERS)
  Only          what answers there: the share page and the files it loads (route_policy.pages("sharing")), a
                robots.txt that turns every crawler away, and the API routes route_policy.SHARING allows, under
                nginx's caps (https_guard.Limits), their body read whole first as nginx does (whole_body). Everything
                else is the share link's bare 404, with no log line but the method at Debug. No cookie in, none
                out; at most REQUESTS a minute from one address; a name that isn't the sharing address's refused
                (main.host_refused, unlogged); no WebSocket.
  main.app      whose guard sees the listener's mark and refuses anything outside SHARING again (route_policy)

The settings are read once, as the server starts (restart settings). Imported once main is (python -m server, after
the settings are started)."""
import collections, functools, ipaddress, logging, math, os, secrets, threading, time

from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse

from . import demo_limits, https_guard, main, route_policy, routes_share_links, server_settings

log = logging.getLogger("sanguity.sharing")
ROBOTS = "User-agent: *\nDisallow: /\n"
REQUESTS, SECONDS = 120, 60   # (designer's call) per address, every path counted; read at each request
MAX_ADDRESSES = 10_000   # demo_limits' cap: past it the least recently seen address goes first
NOT_OPENED_ADDRESS = ("The sharing port isn't opened: it needs a sharing address. Set one on Settings → Install → "
                      "General → Sharing port, then restart.")
NOT_OPENED_CERT = ("The sharing port isn't opened: its Built-in certificate is built-in HTTPS's, and none is set. Set "
                   "the certificate and key under Host, or choose Off for the sharing port's HTTPS, then restart.")
OPENED = "The sharing port is open on %s (%s): only share links and calendar feeds answer there."


def _address(text):
    """An X-Forwarded-For entry's address as ipaddress writes it (an IPv6 one may be in [], either may carry a port),
    or None for anything else."""
    t = text.strip()
    if t.startswith("["):
        t = t[1:t.index("]")] if "]" in t else ""
    elif t.count(":") == 1:
        t = t.split(":", 1)[0]
    try:
        return str(ipaddress.ip_address(t))
    except ValueError:
        return None


def client_of(peer, forwarded, trusted):
    """The address a request is counted by: peer's, unless trusted (SHARING_TRUSTED_PROXIES, as server_settings gives
    it) covers peer; then forwarded's (X-Forwarded-For's values, in order) read from the right, the first entry that
    isn't a trusted proxy, as uvicorn's ProxyHeadersMiddleware does (a client can only add entries on the left). An
    entry that isn't an address stops it at peer; every entry trusted: the first."""
    if not peer or not trusted or not server_settings.proxies_cover(trusted, peer):
        return peer
    hops = [h for v in forwarded for h in v.split(",") if h.strip()]
    for hop in reversed(hops):
        if (a := _address(hop)) is None:
            return peer
        if not server_settings.proxies_cover(trusted, a):
            return a
    return _address(hops[0]) if hops else peer


class Peer:
    def __init__(self, app, trusted):
        self.app, self.trusted = app, trusted

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = scope.get("headers") or []
            peer, port = (scope.get("client") or (None, 0))[:2]
            forwarded = [v.decode("latin-1") for k, v in headers if k.lower() == b"x-forwarded-for"]
            client = client_of(peer, forwarded, self.trusted)
            scope = {**scope, "client": (client, port if client == peer else 0) if client else scope.get("client"),
                     "headers": [(k, v) for k, v in headers
                                 if not (k.lower().startswith(b"x-forwarded-") or k.lower() == b"forwarded")]}
        await self.app(scope, receive, send)


class Window:
    """At most REQUESTS in SECONDS from one address, in fixed windows, in memory. Keyed as demo_limits keys them: a
    salted hash (the salt made per process, never stored), an IPv6 address by its /64, an IPv4-mapped one as IPv4."""
    key = demo_limits.Limits.key

    def __init__(self):
        self._salt = secrets.token_bytes(16)
        self._seen: collections.OrderedDict[str, list] = collections.OrderedDict()
        self._lock = threading.Lock()

    def admit(self, address, now=None):
        """0 when the request is let through (and counted); else the whole seconds, at least 1, until it would be."""
        now = time.monotonic() if now is None else now
        k = self.key(address or "?")
        with self._lock:
            w = self._seen.get(k)
            if w is None or now - w[0] >= SECONDS:
                w = self._seen[k] = [now, 0]
            self._seen.move_to_end(k)
            while len(self._seen) > MAX_ADDRESSES:
                self._seen.popitem(last=False)
            if w[1] >= REQUESTS:
                return max(1, math.ceil(w[0] + SECONDS - now))
            w[1] += 1
            return 0

    def addresses(self):
        with self._lock:
            return len(self._seen)


LIMIT = Window()


def refusal(path, status=404, retry=None):
    """What the app itself answers on the sharing listener where it doesn't serve: the share link's bare answer (404,
    or 429 with Retry-After), with the API's headers on an /api/ path, so it can't be told from a wrong token's."""
    r = routes_share_links._bare(status, retry)
    return main.api_headers(r) if path.startswith("/api/") else r


async def whole_body(receive):
    """(sharing-port 3's review) The request's whole body, read before the app sees the request as nginx reads it
    (https_guard.Limits has capped it: 1 KB on the two routes), or None when the visitor went before it was all here
    (or Limits refused it): then nothing reaches the app, so nothing there fails, nor is logged as an error."""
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


class Only:
    def __init__(self, app, routes, address):
        self.app, self.routes, self.address = app, routes, address

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":   # (uvicorn runs it with ws "none": an upgrade arrives as a plain request)
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        scope = {**scope, route_policy.LISTENER: route_policy.SHARING_MODE,
                 "headers": [(k, v) for k, v in scope.get("headers") or [] if k.lower() != b"cookie"]}

        async def no_cookie(msg):
            if msg["type"] == "http.response.start":
                msg = {**msg, "headers": [(k, v) for k, v in msg.get("headers", ()) if k.lower() != b"set-cookie"]}
            await send(msg)
        path = scope["path"]
        if wait := LIMIT.admit((scope.get("client") or ("?",))[0]):
            return await refusal(path, 429, wait)(scope, receive, no_cookie)
        if (refused := main.host_refused(Request(scope), [self.address], audit=False)) is not None:
            return await refused(scope, receive, no_cookie)
        if (kind := self.kind(scope)) is None:
            log.debug("request %s (not served) 404", scope["method"][:16])
            return await refusal(path)(scope, receive, no_cookie)
        await https_guard.Limits(functools.partial(self.answer, kind))(scope, receive, no_cookie)

    def kind(self, scope):
        """What the request is here: "robots", "page", "api" (a route SHARING allows), or None: not served."""
        method, path = scope["method"], scope["path"]
        if method in ("GET", "HEAD") and path == "/robots.txt":
            return "robots"
        if method in ("GET", "HEAD") and route_policy.served(route_policy.SHARING_MODE, path):
            return "page"
        if path.startswith("/api/"):
            route = route_policy.route_of({**scope, "app": self.routes})
            if route_policy.verdict(route_policy.SHARING_MODE, method, route and route[1]) is route_policy.Verdict.ALLOW:
                return "api"
        return None

    async def answer(self, kind, scope, receive, send):
        """kind's answer: the app's for an allowed route (its whole body read first: whole_body), robots.txt, or the
        page's file from www/ (one that isn't there: the bare 404, as FileResponse would raise)."""
        if kind == "api":
            if (body := await whole_body(receive)) is None:
                return
            return await self.app(scope, replaying(body, receive), send)
        if kind == "robots":
            return await PlainTextResponse(ROBOTS)(scope, receive, send)
        rel = scope["path"].lstrip("/")
        file = os.path.join(main.WWW, rel)
        if not os.path.isfile(file):
            return await refusal(scope["path"])(scope, receive, send)
        cache = {"Cache-Control": main.FONT_CACHE} if rel.startswith("fonts/") else {}
        await FileResponse(file, media_type=main.STATIC_TYPES[os.path.splitext(rel)[1]],
                           headers={**main.PAGE_HEADERS, **cache})(scope, receive, send)


def sharing_app(app):
    """app (main.app) as the sharing listener serves it, outermost first: Peer, Hsts (Built-in certificate with
    HTTPS_HSTS on), NginxHeaders, Only. The settings are read once, now: they're restart settings."""
    address, trusted = server_settings.value("SHARING_ADDRESS"), server_settings.value("SHARING_TRUSTED_PROXIES")
    inner = https_guard.NginxHeaders(Only(app, app, address), main.PAGE_HEADERS)
    if server_settings.value("SHARING_TLS") == "builtin" and server_settings.value("HTTPS_HSTS") == "on":
        inner = https_guard.Hsts(inner)
    return Peer(inner, trusted)
