"""Public demo mode's abuse limits (#1176, spec 5.7).

One address can't flood the demo: at most REQUESTS API requests in REQUESTS_SECONDS and PREVIEWS renders (PREVIEW
routes) in PREVIEWS_SECONDS; past that a 429 with Retry-After. Server-wide at most RENDERING renders run at once; a
further one waits up to RENDER_WAIT seconds, then gets a 503.

Only `/api/` requests count (pages, scripts and styles cost the server almost nothing). A request answered busy isn't
counted, so the window frees up when the oldest admitted request ages out.

No address is kept: the table is keyed by sha256(salt + address), the salt made per process and never stored, and it
holds at most MAX_ADDRESSES keys (the least recently seen goes first). An IPv6 address is keyed by its /64 prefix (an
IPv4 address, or an IPv4-mapped IPv6 one, stays whole as IPv4; anything unparsable is its own key), so rotating addresses inside one /64 doesn't evict
others. Past the cap, a flood from more than MAX_ADDRESSES different networks still evicts the least recently seen
addresses, whose counts then start again. Times are time.monotonic() seconds.

The cap is on addresses (keys), not on what each holds: a key keeps the time of each request it was let through in
its windows, up to REQUESTS (600) plus PREVIEWS (6), so the worst case is MAX_ADDRESSES x 606 times, about 190 MB. In
practice the server's own throughput bounds it well below that: the table holds only what the server answered in the
last REQUESTS_SECONDS.

main.guard calls this in demo mode only; outside it nothing here runs.
"""
import asyncio, collections, contextlib, hashlib, ipaddress, math, secrets, threading, time

from fastapi.responses import JSONResponse

REQUESTS, REQUESTS_SECONDS = 600, 300
PREVIEWS, PREVIEWS_SECONDS = 6, 60
RENDERING, RENDER_WAIT, FULL_RETRY = 2, 5.0, 10
MAX_ADDRESSES = 10_000
BUSY_SAID = "The demo is busy for this address. Try again in a minute."
FULL_SAID = "The demo is busy. Try again in a minute."
BUSY_CODE = "demo_busy"


class Busy(Exception):
    """No render slot came free within RENDER_WAIT."""


class Limits:
    def __init__(self):
        self._salt = secrets.token_bytes(16)
        self._seen: collections.OrderedDict[str, tuple[collections.deque, collections.deque]] = collections.OrderedDict()
        self._lock = threading.Lock()
        self._render = threading.BoundedSemaphore(RENDERING)

    def key(self, address: str) -> str:
        try:
            ip = ipaddress.ip_address(address)
            if ip.version == 6 and ip.ipv4_mapped:
                address = str(ip.ipv4_mapped)
            elif ip.version == 6:
                address = str(ipaddress.ip_network(f"{address}/64", strict=False))
        except ValueError:
            pass
        return hashlib.sha256(self._salt + address.encode("utf-8", "surrogatepass")).hexdigest()

    def admit(self, address: str, preview: bool, now: float | None = None) -> int:
        """0 when the request is let through (and counted); else the whole seconds, at least 1, until it would be."""
        if now is None:
            now = time.monotonic()
        k = self.key(address)
        with self._lock:
            allq, prevq = self._seen.setdefault(k, (collections.deque(), collections.deque()))
            for q, window in ((allq, REQUESTS_SECONDS), (prevq, PREVIEWS_SECONDS)):
                while q and q[0] + window <= now:
                    q.popleft()
            self._seen.move_to_end(k)
            while len(self._seen) > MAX_ADDRESSES:
                self._seen.popitem(last=False)
            waits = []
            if len(allq) >= REQUESTS:
                waits.append(allq[0] + REQUESTS_SECONDS - now if allq else 1)   # (a count of 0 has nothing queued)
            if preview and len(prevq) >= PREVIEWS:
                waits.append(prevq[0] + PREVIEWS_SECONDS - now if prevq else 1)
            if waits:
                return max(1, math.ceil(max(waits)))
            allq.append(now)
            if preview:
                prevq.append(now)
            return 0

    @contextlib.asynccontextmanager
    async def rendering(self):
        """A render slot for the block; Busy when none came free in RENDER_WAIT. The wait never blocks the event loop."""
        deadline = time.monotonic() + RENDER_WAIT
        while not self._render.acquire(blocking=False):   # polled, not a thread: a cancelled wait can't leak a slot
            if time.monotonic() >= deadline:
                raise Busy()
            await asyncio.sleep(0.02)
        try:
            yield
        finally:
            self._render.release()

    def addresses(self) -> int:
        with self._lock:
            return len(self._seen)


LIMITS = Limits()


def busy(retry: int) -> JSONResponse:
    return JSONResponse({"detail": BUSY_SAID, "code": BUSY_CODE}, status_code=429, headers={"Retry-After": str(retry)})


def full() -> JSONResponse:
    return JSONResponse({"detail": FULL_SAID, "code": BUSY_CODE}, status_code=503, headers={"Retry-After": str(FULL_RETRY)})
