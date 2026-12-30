"""Off-site backups (#156), slice 3: an S3-compatible storage as an off-site target (AWS S3, Backblaze B2, Cloudflare
R2, Wasabi, MinIO...). The only code that talks S3.

It imports no network module: every request gets a new connection from net.connection (the one way out, server/net.py)
under the permit it is given (offsite_jobs.permit: the storage's host alone, read again before each request), and
http.client's connection methods are called on that object. http:// is taken only when every address the host has is
on the local network (net.local_address), and the request is then connected to the address checked, never looked up
again (as notify._local_only does).

Signing is SigV4 (AWS4-HMAC-SHA256), with the standard library's hashlib and hmac: the secret key never leaves this
server, only the access key id and a signature derived from the secret, the day, the region and the request. The body's
own SHA-256 is always signed (x-amz-content-sha256, never UNSIGNED-PAYLOAD), and Content-MD5 goes on every PUT and
every part, so the storage refuses bytes changed on the way.

  sign(method, host, path, query, headers, payload_sha256, access_key_id, secret, region, when) -> the headers to send
  Target(permit, endpoint, bucket, prefix, region, addressing, access_key_id, secret, limit_kbps, stop, clock, sleep)
    .write(name, data, lock_until=None)       a small object (the key envelope, Test connection's file)
    .read(name, most=SMALL_MOST) -> bytes
    .put(name, path, sha256, progress=None, lock_until=None)   a sealed copy from a file: one PUT up to SINGLE_MOST,
                                              else a multipart upload of PART-sized parts, aborted on any failure
    .get(name, into, progress=None, most=None) -> its size   into a file made new (mode 600)
    .list() -> [{"name", "size", "at"}]       every object directly in the folder, all pages, or S3Error: never part
    .delete(name)                             (one already gone is fine)
    .lock_on() -> bool or None                whether the bucket has object lock on (None: its answer is about something else)
    .lock_known() -> bool or None             the same, None too where the storage won't say
    .test(deletes, lock_days) -> [{"step", "ok", "said"}]   Test connection
    .abort_stale() -> n                       multipart uploads of copies left unfinished STALE ago, aborted
  S3Error: .said, one of its sentences and the whole message; .code (an error code of the allow-list, or None),
    .status (the HTTP status, or None) and .retry

Nothing the storage says is kept: an answer is read only for the fields used (an error's Code, an upload's UploadId and
ETag, a listing's keys, sizes and times), with expat, refusing a DOCTYPE or an ENTITY (as importers/ccda._prolog), at
most XML_MOST bytes. An error becomes the sentence for its code, from an allow-list; any other is said by its HTTP status
number alone. Its <Message>, a header's text, a body: never in an error, a log line or the database. No exception
raised here carries another in its __context__, so nothing caught rides along.

Each request is tried TRIES times in all when it fails to connect or is answered 500, 502, 503 or 504, SlowDown,
RequestTimeout or InternalError, waiting WAITS between; a refusal is said at once. Over https each small request (every
one but a copy's bytes going or coming: a single PUT of a copy, a part, a download) has SMALL_DEADLINE in all, so an
answer that trickles never holds a run up.
"""
import base64, datetime, hashlib, hmac, ipaddress, os, re, secrets, time, urllib.parse
from xml.parsers import expat
from xml.sax.saxutils import escape

from . import net, offsite

ALGORITHM, SERVICE, REGION_DEFAULT = "AWS4-HMAC-SHA256", "s3", "us-east-1"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_BREAKS = re.compile(r"[\r\n]")


# ---------------------------------------------------------------- SigV4

def _quote(text):
    """RFC 3986 percent-encoding as SigV4 has it: every byte but A-Z a-z 0-9 - _ . ~, in UTF-8."""
    return urllib.parse.quote(text, safe="-_.~")


def canonical_path(path):
    """The request's path, each segment encoded once (S3 is never encoded twice), its slashes kept."""
    return "/".join(_quote(seg) for seg in path.split("/"))


def canonical_query(query):
    """The query, each name and value encoded, sorted by encoded name then value; an empty value is "name="."""
    return "&".join(f"{k}={v}" for k, v in sorted((_quote(str(k)), _quote(str(v))) for k, v in (query or {}).items()))


def _headers(headers):
    """{lower-case name: value with its ends stripped and inner runs of spaces made one}, sorted by name."""
    return dict(sorted((str(k).lower().strip(), re.sub(" +", " ", str(v).strip())) for k, v in headers.items()))


def canonical_request(method, path, query, headers, payload_sha256):
    """SigV4's canonical request: the method, path, query, each header as "name:value\\n", the signed names, the
    payload's hash. headers: every header signed, host, x-amz-date and x-amz-content-sha256 among them."""
    h = _headers(headers)
    return "\n".join([method, canonical_path(path), canonical_query(query), "".join(f"{k}:{v}\n" for k, v in h.items()),
                      ";".join(h), payload_sha256])


def _hmac(key, text):
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def signing_key(secret, day, region):
    """The day's key for this region and S3: an HMAC-SHA256 chain from "AWS4" + secret. Never sent."""
    k = _hmac(("AWS4" + secret).encode("utf-8"), day)
    k = _hmac(k, region)
    k = _hmac(k, SERVICE)
    return _hmac(k, "aws4_request")


def sign(method, host, path, query, headers, payload_sha256, access_key_id, secret, region, when):
    """The headers to send: headers, plus host, x-amz-date, x-amz-content-sha256 and authorization, all of them signed.
    when: epoch seconds (UTC). ValueError for an unsigned payload (the body's own SHA-256, 64 lower-case hex, is always
    signed) or a value that would break a header's line; the message never holds a value."""
    if not isinstance(payload_sha256, str) or not _HEX64.fullmatch(payload_sha256):
        raise ValueError("The payload's SHA-256 is always signed: 64 lower-case hex digits.")
    amzdate = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(when))
    day = amzdate[:8]
    every = {**{str(k).lower(): v for k, v in headers.items()}, "host": host, "x-amz-date": amzdate,
             "x-amz-content-sha256": payload_sha256}
    canonical = canonical_request(method, path, query, every, payload_sha256)
    scope = f"{day}/{region}/{SERVICE}/aws4_request"
    to_sign = "\n".join([ALGORITHM, amzdate, scope, hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
    signature = hmac.new(signing_key(secret, day, region), to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    out = {**_headers(every), "authorization": f"{ALGORITHM} Credential={access_key_id}/{scope}, "
                                               f"SignedHeaders={';'.join(_headers(every))}, Signature={signature}"}
    if any(_BREAKS.search(str(k)) or _BREAKS.search(str(v)) for k, v in out.items()):
        raise ValueError("A header to send would break its line.")
    return out


# ---------------------------------------------------------------- the target

TIMEOUT, XML_MOST, SMALL_MOST = 60, 1 << 20, 1 << 16   # seconds per socket operation; bytes of an answer; of a small object
XML_DEEPEST = 16   # elements inside one another that an answer may nest
LIST_PAGES_MOST, TRIES, WAITS = 100, 3, (2, 8)   # pages of 1000 objects; tries in all; seconds waited before the 2nd, 3rd
PIECE, READ_PIECE = 64 << 10, 1 << 20   # bytes sent at a time; read at a time
_BUCKET = re.compile(r"(?=.{3,63}$)[a-z0-9][a-z0-9.-]*[a-z0-9]")
_DOTTED = re.compile(r"[0-9]+(?:\.[0-9]+){3}")   # an IPv4-shaped name: not a bucket's
_COUNT = re.compile(r"[0-9]{1,18}")
RETRY_CODES, RETRY_STATUS = frozenset({"SlowDown", "RequestTimeout", "InternalError"}), frozenset({500, 502, 503, 504})
SMALL_DEADLINE = 120   # seconds a small request over https may take in all (net.connection's deadline); not a copy's
LOCK_MODE = "COMPLIANCE"
PART, SINGLE_MOST, MOST_PARTS = 16 << 20, 64 << 20, 10000   # a part; the largest copy sent in one PUT; parts at most
STALE = 7 * 86400   # an unfinished multipart upload of a copy this old is aborted (abort_stale)
_ETAG = re.compile(r'"[\x20-\x7e]{0,126}"')
_UPLOAD_ID = re.compile(r"[\x21-\x7e]{1,1024}")
TEST_BODY = b"Sanguity's connection test. Safe to delete.\n"
LOCK_UNSAID = frozenset({400, 403, 404, 405, 501})   # how a storage refuses the object lock question itself (lock_known)
LOCK_UNKNOWN = ("Couldn't tell whether this bucket has object lock: the storage doesn't say, or the key isn't allowed to "
                "ask. Sanguity won't lock copies there.")
LOCK_UNKNOWN_ASKED = ("Couldn't tell whether this bucket has object lock, so copies can't be locked. Set the lock to 0 "
                      "days, or let the key read the bucket's object lock.")
LOCK_OFF_ASKED = ("Object lock isn't on for this bucket, so copies can't be locked. Turn it on when making a bucket, or set "
                  "the lock to 0 days.")


class S3Error(Exception):
    """What went wrong with the storage, in one of these sentences (each the whole message). {status} is a number,
    {why} net.why's words, {host} the storage address's host."""
    ACCESS_DENIED = "The storage refused: its key doesn't have permission for this. Check the key's permissions on the bucket."
    UNKNOWN_KEY = "The storage doesn't know that access key. Check it, or make a new key."
    WRONG_SECRET = "The storage refused the secret key. Check it, or make a new key."
    NO_BUCKET = "The storage has no bucket of that name. Check the bucket, the address and the region."
    WRONG_REGION = ("The storage says the bucket is in another region, or reached another way. Check the region and the "
                    "addressing.")
    SKEWED = "The storage says this server's clock is more than 15 minutes out. Set the server's time right."
    SLOW_DOWN = "The storage asked Sanguity to slow down. It tries again later."
    UNAVAILABLE = "The storage isn't answering just now (HTTP {status}). Sanguity tries again later."
    CHANGED_ON_THE_WAY = ("The storage says the bytes it got weren't the ones sent: they changed on the way. Sanguity tries "
                          "again later.")
    TOO_LARGE_THERE = "The storage refused a copy this large."
    GONE = "That copy isn't at the storage any more."
    OTHER = "The storage refused the request (HTTP {status})."
    NOT_S3 = "The storage's answer isn't one an S3-compatible storage gives."
    UNREACHABLE = "The storage couldn't be reached: {why}."
    NOT_LOCAL = "{host} isn't on the local network, so http:// would send to it without HTTPS. Use https://."
    ADDRESS_FOLDER = ("An S3 address is the storage's address alone, like https://s3.us-west-004.backblazeb2.com, without a "
                      "folder. Put the folder in “Off-site folder within it”.")
    BUCKET_NAME = ("An S3 bucket's name is 3 to 63 small letters, digits, dots and hyphens, starting and ending with a "
                   "letter or a digit.")
    VIRTUAL_DOTS = "A bucket with a dot in its name can't be reached as bucket.address over HTTPS. Choose path addressing."
    NO_SIGN_IN = "The storage's access key and secret key aren't set."
    TOO_BIG = "This backup is too large to send as one S3 copy: the most is 10,000 parts of 16 MB (about 160 GB)."
    CHANGED = "The sealed copy changed while it was being sent, so it wasn't kept."
    LIST_INCOMPLETE = ("The storage's list of copies was incomplete, or not as S3 gives it, so nothing was marked or "
                       "deleted.")
    LIST_TOO_MANY = "The off-site folder holds more than 100,000 objects. Give Sanguity a folder of its own."
    SHORT = "The download ended early. Sanguity tries again later."
    WRONG_SIZE = "The copy at the storage isn't the size Sanguity sent."
    NO_DELETE = ("The storage refused to delete an old copy: its key has no permission to delete. Choose “My storage "
                 "does” under who deletes old copies, or give the key that permission.")
    STOPPED = "Stopped: the app is stopping."
    # the page's field a sentence is about; one with words put in (NOT_LOCAL, UNREACHABLE) is given its field where raised
    FIELD_OF = {ADDRESS_FOLDER: "endpoint", WRONG_REGION: "region", BUCKET_NAME: "bucket", VIRTUAL_DOTS: "bucket",
                NO_BUCKET: "bucket", UNKNOWN_KEY: "access_key_id", NO_SIGN_IN: "access_key_id", WRONG_SECRET: "secret"}

    def __init__(self, said, code=None, status=None, retry=False, field=None):
        super().__init__(said)
        self.said, self.code, self.status, self.retry = said, code, status, retry
        self.field = field or self.FIELD_OF.get(said)


# the error codes S3 gives that are said in words of their own; any other is said by its HTTP status alone
_CODES = {"AccessDenied": S3Error.ACCESS_DENIED, "InvalidAccessKeyId": S3Error.UNKNOWN_KEY,
          "SignatureDoesNotMatch": S3Error.WRONG_SECRET, "NoSuchBucket": S3Error.NO_BUCKET,
          "AuthorizationHeaderMalformed": S3Error.WRONG_REGION, "PermanentRedirect": S3Error.WRONG_REGION,
          "RequestTimeTooSkewed": S3Error.SKEWED, "SlowDown": S3Error.SLOW_DOWN, "BadDigest": S3Error.CHANGED_ON_THE_WAY,
          "XAmzContentSHA256Mismatch": S3Error.CHANGED_ON_THE_WAY, "EntityTooLarge": S3Error.TOO_LARGE_THERE,
          "NoSuchKey": S3Error.GONE, "InternalError": S3Error.UNAVAILABLE, "ServiceUnavailable": S3Error.UNAVAILABLE,
          "RequestTimeout": S3Error.UNAVAILABLE, "NoSuchUpload": S3Error.OTHER,
          "ObjectLockConfigurationNotFoundError": S3Error.OTHER}


class _Unreadable(Exception):
    """An answer that isn't XML, declares a DOCTYPE or an ENTITY, or is larger than XML_MOST."""


def _declared(*_):
    raise _Unreadable()


def _xml(raw):
    """[(path, text)] for every element of an XML answer, in the order each ends: path as "ListBucketResult/Contents/Key",
    each name without its namespace. _Unreadable for anything but XML of at most XML_MOST bytes without a DOCTYPE or
    an ENTITY."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > XML_MOST:
        raise _Unreadable()
    out, stack, texts = [], [], []

    def start(name, _attrs):
        if len(stack) >= XML_DEEPEST:
            raise _Unreadable()
        stack.append(name.rsplit(" ", 1)[-1])
        texts.append([])

    def end(_name):
        out.append(("/".join(stack), "".join(texts.pop())))
        stack.pop()

    def chars(data):
        if texts:
            texts[-1].append(data)

    p = expat.ParserCreate(namespace_separator=" ")
    p.StartDoctypeDeclHandler = p.EntityDeclHandler = _declared
    p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = start, end, chars
    bad = False
    try:
        p.Parse(bytes(raw), True)
    except (_Unreadable, expat.ExpatError, ValueError):
        bad = True
    if bad or not out:
        raise _Unreadable()
    return out


def _fields(raw):
    """{path: text} of an answer's elements (the first of each path), or None when it isn't readable XML."""
    try:
        found = _xml(raw)
    except _Unreadable:
        return None
    out = {}
    for path, text in found:
        out.setdefault(path, text)
    return out


def _refusal(status, raw, too_big):
    """The S3Error for an answer that isn't the one wanted: by its error code, else its status."""
    if too_big:
        return S3Error(S3Error.NOT_S3, None, status)
    fields = _fields(raw) if raw.strip() else {}
    code = (fields or {}).get("Error/Code")
    retry = status in RETRY_STATUS or code in RETRY_CODES
    if code in _CODES:
        return S3Error(_CODES[code].format(status=status), code, status, retry)
    if status >= 500:
        return S3Error(S3Error.UNAVAILABLE.format(status=status), None, status, retry)
    if fields is None:
        return S3Error(S3Error.NOT_S3, None, status)
    return S3Error(S3Error.OTHER.format(status=status), None, status, retry)


def _read_most(resp, most):
    """(at most `most` bytes of resp's body, whether it had more): never more than most + 1 read."""
    out = bytearray()
    try:
        while len(out) <= most:
            piece = resp.read(min(READ_PIECE, most + 1 - len(out)))
            if not piece:
                break
            out += piece
    except net.Errors:
        pass   # (an answer cut short: what came is all there is)
    return bytes(out[:most]), len(out) > most


def _digests(data):
    """(Content-MD5, SHA-256 hex) of a body. MD5 only as S3's Content-MD5 transfer check, never for security."""
    return (base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode("ascii"),
            hashlib.sha256(data).hexdigest())


def _address_of(text):
    try:
        return ipaddress.ip_address(str(text).split("%")[0])
    except ValueError:
        return None


def _endpoint(endpoint):
    """(scheme, host as net.host_of lists it) of a storage's address: https:// or http://, a host and port alone."""
    u = None
    if isinstance(endpoint, str):
        try:
            u = urllib.parse.urlsplit(endpoint.strip())
            u.port
        except ValueError:
            u = None
    if (u is None or u.scheme not in ("http", "https") or not u.hostname or "@" in u.netloc or u.query or u.fragment
            or u.path not in ("", "/")):
        raise S3Error(S3Error.ADDRESS_FOLDER)
    return u.scheme, net.host_of(endpoint.strip())


def _lock_headers(until):
    if until is None:
        return {}
    return {"x-amz-object-lock-mode": LOCK_MODE,
            "x-amz-object-lock-retain-until-date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(until)))}


def _when(text):
    """Epoch seconds of an ISO 8601 time with its zone (S3's LastModified, Initiated), or None."""
    at = None
    try:
        at = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        pass
    if at is None or at.tzinfo is None:
        return None
    try:
        out = int(at.timestamp())
    except (OverflowError, ValueError, OSError):
        return None
    return out if 0 < out < offsite.CALENDAR_END else None   # (a date past the calendar isn't one)


class _File:
    """A file's first `size` bytes to send, hashed beforehand: read again as they're sent, and refused (CHANGED) before
    the last piece leaves when they aren't what was hashed, so the storage never completes another file."""
    def __init__(self, path, size, sha256, md5):
        self.path, self.size, self.sha256, self.md5 = path, size, sha256, md5

    def pieces(self):
        h, left = hashlib.sha256(), self.size
        with open(self.path, "rb") as f:
            while left:
                piece = f.read(min(PIECE, left))
                if not piece:
                    raise S3Error(S3Error.CHANGED)
                h.update(piece)
                left -= len(piece)
                if not left and h.hexdigest() != self.sha256:
                    raise S3Error(S3Error.CHANGED)
                yield piece


def bucket_name_ok(bucket):
    """Whether bucket is an S3 bucket's name: 3 to 63 small letters, digits, dots and hyphens, a letter or a digit at
    each end, no "..", not shaped as an IPv4 address."""
    return isinstance(bucket, str) and bool(_BUCKET.fullmatch(bucket)) and ".." not in bucket and not _DOTTED.fullmatch(bucket)


class Limit:
    """The upload speed limit: a token bucket of rate bytes a second, holding at most max(rate, PIECE) (so one piece
    always fits), full at first. take(n) sleeps for the shortfall, at most 1 second at a time; a rate of 0 never
    sleeps. clock and sleep can be injected (tests)."""

    def __init__(self, rate, clock=time.monotonic, sleep=time.sleep):
        self.rate, self.clock, self.sleep = rate, clock, sleep
        self.capacity = max(rate, PIECE)
        self.tokens, self.at = float(self.capacity), clock()

    def _fill(self):
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + max(0.0, now - self.at) * self.rate)
        self.at = now

    def take(self, n, stop=None):
        if not self.rate:
            return
        self._fill()
        self.tokens -= n
        owed = -self.tokens / self.rate
        while owed > 0:
            if stop:
                stop()
            step = min(1.0, owed)
            self.sleep(step)
            owed -= step
        self._fill()


class Target:
    """An S3-compatible bucket (and a folder in it) as an off-site target. Every request is made through net.py under
    permit; stop() is asked between pieces and pages, and raises STOPPED once it says yes."""

    def __init__(self, permit, endpoint, bucket, prefix="", region="", addressing="path", access_key_id="", secret="",
                 limit_kbps=0, stop=None, clock=time.time, sleep=time.sleep):
        self.scheme, self.endpoint_host = _endpoint(endpoint)
        if not bucket_name_ok(bucket):
            raise S3Error(S3Error.BUCKET_NAME)
        if addressing not in ("path", "virtual"):
            raise ValueError("The addressing is path or virtual.")
        if addressing == "virtual" and "." in bucket and self.scheme == "https":
            raise S3Error(S3Error.VIRTUAL_DOTS)
        if not access_key_id or not secret:
            raise S3Error(S3Error.NO_SIGN_IN)
        self.permit, self.bucket, self.addressing = permit, bucket, addressing
        self.failed_field = None   # test(): the page's field its failed step is about, or none
        self.prefix = (prefix or "").strip("/")
        self.region = region or REGION_DEFAULT
        self.host = f"{bucket}.{self.endpoint_host}" if addressing == "virtual" else self.endpoint_host
        self.url = f"{self.scheme}://{self.host}/"
        self._key_id, self._secret = access_key_id, secret
        self._stop, self._clock, self._sleep = stop, clock, sleep
        self._limit = Limit(int(limit_kbps or 0) * 1024, clock, sleep)

    # ---- where

    def key(self, name):
        """The object's key in the bucket: the folder, then name."""
        return f"{self.prefix}/{name}" if self.prefix else name

    def address(self, name):
        """(the request's path, its Host) for the object name, or for the bucket itself (None)."""
        key = None if name is None else self.key(name)
        if self.addressing == "virtual":
            return "/" + (key or ""), self.host
        return f"/{self.bucket}/{key}" if key else f"/{self.bucket}", self.host

    def _check_stop(self):
        if self._stop is not None and self._stop():
            raise S3Error(S3Error.STOPPED)

    def _ip(self):
        """The address to connect to over http:// (every address the name has checked to be local), else None."""
        if self.scheme != "http":
            return None
        name = urllib.parse.urlsplit(self.url).hostname
        a = _address_of(name)
        if a is not None:
            if not net.local_address(a):
                raise S3Error(S3Error.NOT_LOCAL.format(host=self.endpoint_host), field="endpoint")
            return None
        why, ips = None, None
        try:
            ips = net.resolve(self.permit, self.url)
        except net.Errors as e:
            why = net.why(e)
        if why is not None:
            raise S3Error(S3Error.UNREACHABLE.format(why=why), retry=True, field="endpoint")
        if not ips or not all((a := _address_of(i)) is not None and net.local_address(a) for i in ips):
            raise S3Error(S3Error.NOT_LOCAL.format(host=self.endpoint_host), field="endpoint")
        return ips[0]

    # ---- one request

    def _request(self, method, name=None, query=None, headers=None, body=None, want=(200,), stream=False, progress=None,
                 stoppable=True, error_body=False, small=True):
        """Make a request, tried again as the module says. body: bytes or a _File. Returns (status, headers, the body up to
        XML_MOST), or with stream (resp, conn) for the caller to read and close. stoppable False: made even once stop()
        says yes (an abort). error_body: a 200 whose answer is an <Error> is that error (CompleteMultipartUpload).
        small False: a copy's bytes (a part, a download), with no deadline over https; a _File never has one."""
        for attempt in range(TRIES):
            if attempt:
                self._sleep(WAITS[attempt - 1])
            try:
                return self._once(method, name, query or {}, dict(headers or {}), body, want, stream, progress, stoppable,
                                  error_body, small and not isinstance(body, _File))
            except S3Error as e:
                if not e.retry or attempt == TRIES - 1:
                    raise

    def _once(self, method, name, query, headers, body, want, stream, progress, stoppable, error_body, small):
        if stoppable:
            self._check_stop()
        path, _ = self.address(name)
        ip = self._ip()
        deadline = time.monotonic() + SMALL_DEADLINE if small and self.scheme == "https" else None
        conn = net.connection(self.permit, self.url, ip=ip, timeout=TIMEOUT, deadline=deadline)
        if isinstance(body, _File):
            md5, sha, size = body.md5, body.sha256, body.size
        else:
            body = bytes(body or b"")
            (md5, sha), size = _digests(body), len(body)
        if method in ("PUT", "POST"):
            headers["content-md5"] = md5
        signed = sign(method, self.host, path, query, headers, sha, self._key_id, self._secret, self.region, self._clock())
        line = canonical_path(path) + ("?" + canonical_query(query) if query else "")
        why, resp = None, None
        try:
            conn.putrequest(method, line, skip_host=True, skip_accept_encoding=True)
            for k, v in signed.items():
                conn.putheader(k, v)
            if method in ("PUT", "POST"):
                conn.putheader("content-length", str(size))
            conn.endheaders()
            self._send(conn, body, size, progress, stoppable)
            resp = conn.getresponse()
        except net.Errors as e:
            why = net.why(e)
        except BaseException:
            conn.close()
            raise
        if why is not None:
            conn.close()
            raise S3Error(S3Error.UNREACHABLE.format(why=why), retry=True, field="endpoint")
        if resp.status not in want:
            raw, too_big = _read_most(resp, XML_MOST)
            conn.close()
            raise _refusal(resp.status, raw, too_big)
        if stream:
            return resp, conn
        raw, too_big = _read_most(resp, XML_MOST)
        conn.close()
        if too_big:
            raise S3Error(S3Error.NOT_S3, None, resp.status)
        if error_body and (_fields(raw) or {}).get("Error/Code") is not None:
            raise _refusal(500, raw, False)   # (S3: a 200 whose answer is an error is that error, as a 500 would be)
        return resp.status, resp.headers, raw

    def _send(self, conn, body, size, progress, stoppable=True):
        pieces = body.pieces() if isinstance(body, _File) else (body[i:i + PIECE] for i in range(0, len(body), PIECE))
        done = 0
        stop = self._check_stop if stoppable else None
        for piece in pieces:
            if stop:
                stop()
            self._limit.take(len(piece), stop)
            conn.send(piece)
            done += len(piece)
            if progress:
                progress(done, size)

    # ---- objects

    def write(self, name, data, lock_until=None):
        """A small object (the key envelope, the connection test's file), locked until lock_until (epoch seconds) if
        given."""
        self._request("PUT", name, headers=_lock_headers(lock_until), body=bytes(data))

    def read(self, name, most=SMALL_MOST):
        """A small object's bytes: WRONG_SIZE for one larger than most, before its body is read."""
        resp, conn = self._request("GET", name, stream=True)
        try:
            n = self._length(resp, most)
            out, _ = _read_most(resp, n)
        finally:
            conn.close()
        if len(out) < n:
            raise S3Error(S3Error.SHORT)
        return out

    @staticmethod
    def _length(resp, most):
        length = resp.getheader("Content-Length") or ""
        if not _COUNT.fullmatch(length):
            raise S3Error(S3Error.NOT_S3, None, resp.status)
        if most is not None and int(length) > most:
            raise S3Error(S3Error.WRONG_SIZE, None, resp.status)
        return int(length)

    def put(self, name, path, sha256, progress=None, lock_until=None):
        """Send the sealed copy at path as name, locked until lock_until (epoch seconds) if given. sha256: its hash as
        sealed (offsite.seal_file), checked against the file before it's sent and again as it's read for sending:
        CHANGED, and nothing kept, if it differs. Larger than SINGLE_MOST, in parts (TOO_BIG past MOST_PARTS, before
        anything is sent)."""
        size = os.path.getsize(path)
        if size > SINGLE_MOST:
            return self._parts(name, path, size, sha256, progress, lock_until)
        md5, h, size = hashlib.md5(usedforsecurity=False), hashlib.sha256(), 0
        with open(path, "rb") as f:
            while piece := f.read(READ_PIECE):
                md5.update(piece)
                h.update(piece)
                size += len(piece)
        if h.hexdigest() != sha256:
            raise S3Error(S3Error.CHANGED)
        body = _File(path, size, sha256, base64.b64encode(md5.digest()).decode("ascii"))
        self._request("PUT", name, headers=_lock_headers(lock_until), body=body, progress=progress)

    def _parts(self, name, path, size, sha256, progress, lock_until):
        """A multipart upload: CreateMultipartUpload (with the lock), each part's bytes with their own SHA-256 signed
        and Content-MD5, the whole file's SHA-256 checked against sha256, then Complete. Any failure once it began
        aborts it (its own failure ignored), then is raised as it was."""
        parts = -(-size // PART)
        if parts > MOST_PARTS:
            raise S3Error(S3Error.TOO_BIG)
        _, _, raw = self._request("POST", name, {"uploads": ""}, headers=_lock_headers(lock_until))
        upload = (_fields(raw) or {}).get("InitiateMultipartUploadResult/UploadId") or ""
        if not _UPLOAD_ID.fullmatch(upload):
            raise S3Error(S3Error.NOT_S3)
        try:
            tags, whole, done = [], hashlib.sha256(), 0
            with open(path, "rb") as f:
                for n in range(1, parts + 1):
                    data = f.read(min(PART, size - done))
                    if len(data) != min(PART, size - done):
                        raise S3Error(S3Error.CHANGED)
                    whole.update(data)
                    _, headers, _ = self._request("PUT", name, {"partNumber": str(n), "uploadId": upload}, body=data,
                                                  progress=(lambda d, _n, at=done: progress(at + d, size)) if progress else None,
                                                  small=False)
                    tag = headers.get("ETag") or ""
                    if not _ETAG.fullmatch(tag):
                        raise S3Error(S3Error.NOT_S3)
                    tags.append(tag)
                    done += len(data)
            if whole.hexdigest() != sha256:
                raise S3Error(S3Error.CHANGED)
            body = ("<CompleteMultipartUpload>" + "".join(f"<Part><PartNumber>{n}</PartNumber><ETag>{escape(t)}</ETag></Part>"
                                                          for n, t in enumerate(tags, 1)) + "</CompleteMultipartUpload>")
            self._request("POST", name, {"uploadId": upload}, body=body.encode("utf-8"), error_body=True)
        except Exception:   # weakened: any failure once the upload began aborts it, then is raised as it was
            self._abort(name, upload)
            raise

    def _abort(self, name, upload):
        """AbortMultipartUpload, once, even while stopping; its own failure is ignored (abort_stale tries again)."""
        try:
            self._request("DELETE", name, {"uploadId": upload}, want=(200, 204), stoppable=False)
        except (S3Error, net.Refused):
            pass

    def get(self, name, into, progress=None, most=None):
        """Download name into the file into, made new (mode 600); its size. WRONG_SIZE for one larger than most, before
        its body is read; SHORT, and into removed, for a download cut short (or STOPPED)."""
        resp, conn = self._request("GET", name, stream=True, small=False)
        try:
            n = self._length(resp, most)
            fd = os.open(into, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            got, kept = 0, False
            try:
                with os.fdopen(fd, "wb") as f:
                    while got < n:
                        self._check_stop()
                        piece = None
                        try:
                            piece = resp.read(min(READ_PIECE, n - got))
                        except net.Errors:
                            pass   # (cut short: said below)
                        if not piece:
                            break
                        f.write(piece)
                        got += len(piece)
                        if progress:
                            progress(got, n)
                if got < n:
                    raise S3Error(S3Error.SHORT)
                kept = True
            finally:
                if not kept:
                    try:
                        os.remove(into)
                    except FileNotFoundError:
                        pass
        finally:
            conn.close()
        return n

    def delete(self, name):
        """Delete name; one already gone is fine. NO_DELETE when the storage refuses it."""
        refused = None
        try:
            self._request("DELETE", name, want=(200, 204))
        except S3Error as e:
            if e.code == "NoSuchKey":
                return
            if e.status != 403 or e.code not in (None, "AccessDenied"):
                raise
            refused = S3Error(S3Error.NO_DELETE, e.code, e.status)
        if refused is not None:
            raise refused

    def lock_on(self):
        """Whether the bucket has object lock on, None when it answers with something else (a storage that ignores the
        question and lists the bucket). S3Error for a refusal or an answer that isn't XML."""
        try:
            _, _, raw = self._request("GET", None, {"object-lock": ""})
        except S3Error as e:
            if e.code == "ObjectLockConfigurationNotFoundError":
                return False
            raise
        fields = _fields(raw)
        if fields is None:
            raise S3Error(S3Error.NOT_S3)
        if "ObjectLockConfiguration" not in fields:
            return None
        return fields.get("ObjectLockConfiguration/ObjectLockEnabled") == "Enabled"

    def lock_known(self):
        """lock_on(), or None where the storage refuses the question itself: it has no such request (Cloudflare R2), or
        the key may not ask. Never None for a question that only failed (not answering, asked to slow down, a refusal
        with a reason of its own, an answer that isn't the storage's): that's raised, as the bucket may have a lock."""
        try:
            return self.lock_on()
        except S3Error as e:
            if (e.retry or e.status not in LOCK_UNSAID or e.code not in (None, "AccessDenied")
                    or e.said == S3Error.NOT_S3):
                raise
        return None

    def test(self, deletes="sanguity", lock_days=0):
        """Test connection: write a test file (sanguity-test-<16 hex>.txt, TEST_BODY), list the folder, read it back,
        delete it (left for the storage's own rule with deletes "storage"), then whether copies can be locked:
        [{"step", "ok", "said"}], each said in words, ending at the first that fails (its said the error's sentence).
        Nothing is raised for the storage's refusals or the gateway's."""
        name = f"sanguity-test-{secrets.token_hex(8)}.txt"
        steps, left = [], False

        def step(what, ok, said):
            steps.append({"step": what, "ok": ok, "said": said})
            return ok
        current = "write"
        try:
            self.write(name, TEST_BODY)
            left = deletes != "storage"
            step("write", True, f"Wrote a test file, {name}.")
            current = "list"
            there = any(x["name"] == name for x in self.list())
            if not step("list", there, "Listed the folder, and the test file is there." if there else
                        "Listed the folder, but the test file isn't in it."):
                return steps
            current = "read"
            same = self.read(name) == TEST_BODY
            if not step("read", same, "Read the test file back, unchanged." if same else
                        "Read the test file back, but it had changed."):
                return steps
            current = "delete"
            if deletes == "storage":
                step("delete", True, "Left the test file for your storage's own rule to delete, as “My storage does” asks.")
            else:
                self.delete(name)
                left = False
                step("delete", True, "Deleted the test file.")
            current = "lock"
            locks = self.lock_known()
            if locks is None:   # (said as unknown, never as "isn't on"; a lock asked for isn't promised)
                step("lock", not lock_days, LOCK_UNKNOWN_ASKED if lock_days else LOCK_UNKNOWN)
            elif locks:
                step("lock", True, "Object lock is on for this bucket, so copies can be locked.")
            elif not lock_days:
                step("lock", True, "Object lock isn't on for this bucket. Copies aren't locked.")
            else:
                step("lock", False, LOCK_OFF_ASKED)
        except (S3Error, net.Refused) as e:
            self.failed_field = getattr(e, "field", None)
            step(current, False, str(e))
        finally:
            if left:   # a step after the write failed: the test file goes all the same, quietly
                try:
                    self.delete(name)
                except (S3Error, net.Refused):
                    pass
        return steps

    def abort_stale(self):
        """Abort the multipart uploads of copies (offsite.NAME, directly in the folder) begun more than STALE ago and
        never finished (a stop in the middle). Returns how many."""
        prefix = f"{self.prefix}/" if self.prefix else ""
        _, _, raw = self._request("GET", None, {"uploads": "", "prefix": prefix})
        try:
            found = _xml(raw)
        except _Unreadable:
            found = None
        if found is None or found[-1][0] != "ListMultipartUploadsResult":
            raise S3Error(S3Error.NOT_S3)
        now, n, upload = self._clock(), 0, {}
        for path, text in found:
            if path.startswith("ListMultipartUploadsResult/Upload/"):
                upload[path.rsplit("/", 1)[1]] = text
            elif path == "ListMultipartUploadsResult/Upload":
                key, uid, at = upload.get("Key") or "", upload.get("UploadId") or "", _when(upload.get("Initiated"))
                upload = {}
                name = key[len(prefix):] if key.startswith(prefix) else None
                if name and offsite.NAME.fullmatch(name) and _UPLOAD_ID.fullmatch(uid) and at is not None \
                        and at < now - STALE:
                    self._abort(name, uid)
                    n += 1
        return n

    def list(self):
        """Every object directly in the folder (none in a folder below it): [{"name", "size", "at"}], by name. The
        listing is whole or S3Error: LIST_INCOMPLETE or NOT_S3 for a page that isn't as S3 gives it, LIST_TOO_MANY past
        LIST_PAGES_MOST pages. Nothing partial is ever returned."""
        prefix = f"{self.prefix}/" if self.prefix else ""
        found, token = {}, None
        for _ in range(LIST_PAGES_MOST):
            self._check_stop()
            query = {"list-type": "2", "prefix": prefix, **({"continuation-token": token} if token else {})}
            _, _, raw = self._request("GET", None, query)
            items, token = _listing(raw, prefix)
            for item in items:
                found[item["name"]] = item
            if token is None:
                return [found[n] for n in sorted(found)]
        raise S3Error(S3Error.LIST_TOO_MANY)


def _listing(raw, prefix):
    """(the page's objects directly under prefix, the next page's token or None) from a ListObjectsV2 answer."""
    try:
        found = _xml(raw)
    except _Unreadable:
        found = None
    if found is None or found[-1][0] != "ListBucketResult":
        raise S3Error(S3Error.NOT_S3)
    items, item, truncated, token, ok = [], {}, None, None, True
    for path, text in found:
        if path.startswith("ListBucketResult/Contents/"):
            field = path[len("ListBucketResult/Contents/"):]
            if field in ("Key", "Size", "LastModified"):
                ok = ok and field not in item
                item[field] = text
        elif path == "ListBucketResult/Contents":
            got = _item(item, prefix)
            ok = ok and got is not False
            if got:
                items.append(got)
            item = {}
        elif path == "ListBucketResult/IsTruncated":
            ok = ok and truncated is None and text in ("true", "false")
            truncated = text == "true"
        elif path == "ListBucketResult/NextContinuationToken":
            token = text
    if not ok or truncated is None or (truncated and not token):
        raise S3Error(S3Error.LIST_INCOMPLETE)
    return items, token if truncated else None


def _item(item, prefix):
    """One listed object as {"name", "size", "at"}, None when it isn't directly in the folder, False when it isn't
    as S3 gives it (no key, a key outside the prefix asked for, a size or a time that isn't one)."""
    key, size, at = item.get("Key"), item.get("Size", ""), _when(item.get("LastModified"))
    if not key or not key.startswith(prefix) or not _COUNT.fullmatch(size) or at is None:
        return False
    name = key[len(prefix):]
    if not name or "/" in name:
        return None
    return {"name": name, "size": int(size), "at": at}
