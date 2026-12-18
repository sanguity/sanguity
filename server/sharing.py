"""The sharing port's listener (#1339, docs/superpowers/specs/2026-12-11-sharing-port-design.md 5.3): the app as
python -m server serves it on SHARING_PORT, for the internet. Outermost first:

  Peer          the client address is the connection's, unless it's one of SHARING_TRUSTED_PROXIES; then the last
                address in X-Forwarded-For that isn't (as uvicorn's ProxyHeadersMiddleware reads it). Then every
                X-Forwarded-* and Forwarded header is dropped, so nothing behind reads one a client wrote.
  Hsts          with SHARING_TLS=builtin and HTTPS_HSTS on, as built-in HTTPS (https_guard.Hsts)
  NginxHeaders  nginx.conf's headers on every answer, its refusals too (https_guard.NginxHeaders, main.PAGE_HEADERS)
  Only          what answers there: the share page and the files it loads (route_policy.pages("sharing")), a
                robots.txt that turns every crawler away, and the API routes route_policy.SHARING allows, under
                nginx's caps (https_guard.Limits). Everything else is the share link's bare 404, with no log line but
                the method at Debug. No cookie in, none out; at most REQUESTS a minute from one address; a name
                that isn't the sharing address's refused (main.host_refused, unlogged); no WebSocket.
  main.app      whose guard sees the listener's mark and refuses anything outside SHARING again (route_policy)

The settings are read once, as the server starts (restart settings). Imported once main is (python -m server, after
the settings are started)."""
import collections, ipaddress, logging, math, secrets, threading, time

from . import demo_limits, server_settings

log = logging.getLogger("sanguity.sharing")
REQUESTS, SECONDS = 120, 60   # (designer's call) per address, every path counted; read at each request
MAX_ADDRESSES = 10_000   # demo_limits' cap: past it the least recently seen address goes first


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
