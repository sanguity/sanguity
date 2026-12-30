"""Off-site backups (#156), slice 7: a WebDAV folder as an off-site target (Nextcloud, ownCloud, a NAS, a Storage Box...).
The only code that talks WebDAV.

It imports no network module: every request gets a new connection from net.connection (the one way out, server/net.py)
under the permit it is given (offsite_jobs.permit: the server's host alone, read again before each request), and
http.client's connection methods are called on that object. https:// is required except when every address the host has
is on the local network (net.local_address), and the request is then connected to the address checked, never looked up
again (as offsite_s3._ip and notify._local_only do).

Nothing is ever sent under its own name: many servers write a PUT in place as it arrives, so one cut short would leave
a part of a file there, over what was. A file goes up under a name of its own (TEMP), its size is asked back, and only
then is it renamed (MOVE); a server without MOVE is refused, by Test connection too. What each stop leaves:
  - in the PUT, or before the MOVE: the real name as it was, and a TEMP file. A failure deletes it at once; one a kill
    left is deleted before this install's next copy (abort_stale), or by any install once it's STALE old;
  - in the MOVE: the real name is the old file, the new one, or (a server that deletes the old one first, or copies)
    gone or part of the new one, with the TEMP file still whole: it's tried again. After a kill there, a copy listed
    with another size than it was sent with isn't good (offsite_jobs._mark), and the key envelope is always under a
    new number, so the one before it is still whole (offsite_jobs._envelope).
TEMP matches neither offsite.NAME nor offsite.ENVELOPE, so nothing takes one for a copy or a key envelope.

  Target(permit, endpoint, prefix="", user="", password="", limit_kbps=0, stop=None, clock=time.time, sleep=time.sleep,
         owner=None, dated=True)              owner: the install's id, so abort_stale knows its own TEMP files; dated:
                                              whether list() refuses copies and envelopes without a date
    .write(name, data, lock_until=None)       a small object (the key envelope, Test connection's file) under a free
                                              name: TAKEN for one that's there, which stays as it is
    .read(name, most=SMALL_MOST) -> bytes
    .put(name, path, sha256, progress=None, lock_until=None)   a sealed copy, in place of one of that name
    .get(name, into, progress=None, most=None) -> its size   into a file made new (mode 600)
    .list() -> [{"name", "size", "at"}]       direct child files in the folder (collections and subfolders skipped),
                                              whole or an error; at: None for a file of another kind without a date
    .delete(name)                             (one already gone is fine)
    .quota() -> {"available", "used"} | None  WebDAV quota properties (RFC 4331), when returned
    .lock_on() -> False                       WebDAV targets have no S3 object lock
    .abort_stale() -> n                       TEMP files left by a stop, deleted
    .test(deletes="sanguity", lock_days=0) -> [{"step", "ok", "said"}]   Test connection
  WebDAVError: .said, one of its sentences and the whole message; .code (or None), .status (HTTP status or None), .retry

XML parsing refuses any DOCTYPE, ENTITY, unparsed entity or notation declaration via expat (and disables parameter
entity parsing) and caps answers at XML_MOST bytes before parsing with xml.etree.ElementTree. Errors never carry server
bodies, headers, usernames or passwords, and no exception raised here carries another in its __context__.
"""
import base64, datetime, email.utils, hashlib, ipaddress, os, re, secrets, select, time, urllib.parse
from xml.etree import ElementTree as ET
from xml.parsers import expat

from . import net, offsite, offsite_s3

TIMEOUT, XML_MOST, SMALL_MOST = 60, 1 << 20, 1 << 16   # seconds per socket operation; bytes of an answer; of a small object
ANSWER, EARLY = 600, 5   # seconds for the answer to a whole upload or a MOVE (a proxy may pass it on, a server copy, first);
# for one given before the whole body was taken
STALE = 7 * 86400   # a TEMP file of any install's this old is deleted (abort_stale)
TRIES, WAITS = 3, (2, 8)
PIECE, READ_PIECE = 64 << 10, 1 << 20
SMALL_DEADLINE = 120
RETRY_STATUS = frozenset({500, 502, 503, 504})
TEMP = re.compile(r"sanguity-sending-([0-9a-f]{12})-[0-9a-f]{16}\.sge")   # a file on its way: whose, and a random part.
# (No leading dot or .part: servers hide or refuse those)
_COUNT = re.compile(r"[0-9]{1,18}")
_SIGNED_INT = re.compile(r"-?[0-9]{1,18}")
_HTTP_OK = re.compile(r"HTTP/\d(?:\.\d)?\s+(2\d\d)\b")
TEST_BODY = b"Sanguity's connection test. Safe to delete.\n"
_PROPFIND_LIST = (b'<?xml version="1.0" encoding="utf-8"?>'
                  b'<d:propfind xmlns:d="DAV:"><d:prop>'
                  b'<d:resourcetype/><d:getcontentlength/><d:getlastmodified/>'
                  b'</d:prop></d:propfind>')
_PROPFIND_SIZE = (b'<?xml version="1.0" encoding="utf-8"?>'
                  b'<d:propfind xmlns:d="DAV:"><d:prop>'
                  b'<d:getcontentlength/>'
                  b'</d:prop></d:propfind>')
_PROPFIND_QUOTA = (b'<?xml version="1.0" encoding="utf-8"?>'
                   b'<d:propfind xmlns:d="DAV:"><d:prop>'
                   b'<d:quota-available-bytes/><d:quota-used-bytes/>'
                   b'</d:prop></d:propfind>')


class WebDAVError(Exception):
    """What went wrong with the WebDAV server, in one of these fixed sentences."""
    UNAUTHORIZED = "The WebDAV server refused the user name or password (401). Check them, or make a new app password."
    FORBIDDEN = "The WebDAV server refused this action (403). Check the account's permissions on that folder."
    NOT_FOUND = "That folder or copy wasn't found on the WebDAV server (404). Check the folder address."
    CONFLICT = "The WebDAV server couldn't create or write in that folder (409). Make sure the parent folder exists."
    METHOD_NOT_ALLOWED = "The server refused a WebDAV request (405). Check that this address is a WebDAV folder."
    TOO_LARGE_THERE = ("The WebDAV server refused a file this large (413). WebDAV uploads are sent as one request, so "
                       "check the server's upload size limit (for example, Nextcloud or its reverse proxy).")
    UPLOAD_FAILED = ("The upload broke off before it finished. WebDAV uploads are sent as one request, so the server's "
                     "upload size limit or timeout may be too low (for example, Nextcloud or its reverse proxy).")
    INSUFFICIENT_STORAGE = "The WebDAV server says there isn't enough space (507)."
    UNAVAILABLE = "The WebDAV server isn't answering just now (HTTP {status}). Sanguity tries again later."
    OTHER = "The WebDAV server refused the request (HTTP {status})."
    NOT_WEBDAV = "The server's answer isn't one a WebDAV server gives."
    UNREACHABLE = "The WebDAV server couldn't be reached: {why}."
    NOT_LOCAL = "{host} isn't on the local network, so http:// would send your password without HTTPS. Use https://."
    BAD_ADDRESS = ("The WebDAV address must be an https:// folder URL (or http:// on your local network), without a user "
                   "name, password, query or fragment.")
    NO_SIGN_IN = "The WebDAV user name and password aren't set."
    BAD_NAME = "That isn't a valid file name or folder for WebDAV."
    CHANGED = "The sealed copy changed while it was being sent, so it wasn't kept."
    SHORT = "The download ended early. Sanguity tries again later."
    WRONG_SIZE = "The copy at the WebDAV server isn't the size Sanguity sent."
    NO_MOVE = ("The WebDAV server refused to rename a file (HTTP {status}). Sanguity sends each file under a temporary "
               "name and renames it once it's whole, so the server and this account must allow renaming.")
    TAKEN = "The WebDAV server has a file of that name already, so it was left as it is. Sanguity tries again later."
    LIST_INCOMPLETE = ("The WebDAV server's list of the folder was incomplete, so nothing was marked or deleted. Check "
                       "that this account can read every file of Sanguity's there, or give Sanguity a folder of its own.")
    LIST_TOO_MANY = "The off-site folder holds too many files to list. Give Sanguity a folder of its own."
    NO_DATE = ("The WebDAV server doesn't say when its files were last changed, which Sanguity needs to tell old copies "
               "from new ones, so nothing was marked or deleted.")
    NO_DELETE = ("The WebDAV server refused to delete an old copy (403). Choose “My storage does” under who deletes old "
                 "copies, or give the account delete permission.")
    GONE = "That copy isn't at the WebDAV server any more."
    STOPPED = "Stopped: the app is stopping."
    # the page's field a sentence is about; one with words put in (NOT_LOCAL, UNREACHABLE), and NO_SIGN_IN (the user name
    # or the password), are given theirs where raised
    FIELD_OF = {BAD_ADDRESS: "endpoint", NOT_FOUND: "endpoint", CONFLICT: "endpoint", METHOD_NOT_ALLOWED: "endpoint",
                TOO_LARGE_THERE: "endpoint", UPLOAD_FAILED: "endpoint", UNAUTHORIZED: "password", BAD_NAME: "prefix"}

    def __init__(self, said, code=None, status=None, retry=False, field=None):
        super().__init__(said)
        self.said, self.code, self.status, self.retry = said, code, status, retry
        self.field = field or self.FIELD_OF.get(said)


class _Unreadable(Exception):
    """XML that is oversized, malformed, or declares a DOCTYPE, ENTITY or notation."""


def _declared(*_):
    raise _Unreadable()


def _safe_xml_tree(raw):
    """Parse raw XML into an ElementTree element after verifying size <= XML_MOST and rejecting any DOCTYPE, ENTITY,
    unparsed entity or notation declaration via expat."""
    if not isinstance(raw, (bytes, bytearray)) or not raw or len(raw) > XML_MOST:
        raise _Unreadable()
    data = bytes(raw)
    p = expat.ParserCreate()
    p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    p.StartDoctypeDeclHandler = _declared
    p.EntityDeclHandler = _declared
    p.UnparsedEntityDeclHandler = _declared
    p.NotationDeclHandler = _declared
    ok = False
    try:
        p.Parse(data, True)
        ok = True
    except (_Unreadable, expat.ExpatError, ValueError, LookupError):
        ok = False
    if not ok:
        raise _Unreadable() from None
    root = None
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError):
        root = None
    if root is None:
        raise _Unreadable() from None
    return root


def _response_ok(resp_elem):
    """True unless the <response> itself has a non-2xx <status> child."""
    status_el = _child(resp_elem, "status")
    if status_el is None:
        return True
    return bool(_HTTP_OK.match((status_el.text or "").strip()))


def _href_path(href_el, scheme, host):
    """Normalized unquoted path from <href>, or None if missing, malformed, or pointing at another scheme/host."""
    if href_el is None or not href_el.text:
        return None
    raw = href_el.text.strip()
    if not raw or any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return None
    u = None
    try:
        u = urllib.parse.urlsplit(raw)
        if u.port is not None and not 1 <= u.port <= 65535:
            return None
    except ValueError:
        return None
    if u.scheme or u.netloc:
        if u.scheme.lower() != scheme or net.host_of(raw) != host:
            return None
    path = urllib.parse.unquote(u.path or "")
    if not path.startswith("/"):
        path = "/" + path
    return path


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(elem, name):
    for ch in elem:
        if _local(ch.tag) == name:
            return ch
    return None


def _children(elem, name):
    return [ch for ch in elem if _local(ch.tag) == name]


def _ok_props(resp_elem):
    """List of <prop> elements from <propstat> sections with a 2xx <status>."""
    out = []
    for ps in _children(resp_elem, "propstat"):
        status_el = _child(ps, "status")
        if status_el is None or not _HTTP_OK.match((status_el.text or "").strip()):
            continue
        prop = _child(ps, "prop")
        if prop is not None:
            out.append(prop)
    return out


def _entry(resp_elem):
    """(whether it's a collection, its size or None, when it was last changed or None) of one <response>."""
    is_dir, size, at = False, None, None
    for prop in _ok_props(resp_elem):
        rt = _child(prop, "resourcetype")
        if rt is not None and _child(rt, "collection") is not None:
            is_dir = True
        cl = _child(prop, "getcontentlength")
        if cl is not None and _COUNT.fullmatch((cl.text or "").strip()):
            size = int(cl.text.strip())
        lm = _child(prop, "getlastmodified")
        if lm is not None:
            at = _when(lm.text)
    return is_dir, size, at


def _read_most(resp, most, raise_on_error=False):
    out = bytearray()
    err = False
    try:
        while len(out) <= most:
            piece = resp.read(min(READ_PIECE, most + 1 - len(out)))
            if not piece:
                break
            out += piece
    except net.Errors:
        err = True
    if err and raise_on_error:
        raise WebDAVError(WebDAVError.SHORT, retry=True) from None
    return bytes(out[:most]), len(out) > most


def _address_of(text):
    try:
        return ipaddress.ip_address(str(text).split("%")[0])
    except ValueError:
        return None


def _clean_segment(seg):
    if not seg or seg in (".", "..") or "\\" in seg or "/" in seg or any(ord(c) < 32 or ord(c) == 127 for c in seg):
        return None
    return seg


def _encode_path(path):
    return "/".join(urllib.parse.quote(seg, safe="-_.~") for seg in path.split("/"))


def _endpoint(endpoint):
    """(scheme, host as net.host_of lists it, normalized base path without trailing slash)."""
    u = None
    if isinstance(endpoint, str):
        s = endpoint.strip()
        if s and not any(ord(c) < 32 or ord(c) == 127 for c in s) and " " not in s:
            try:
                u = urllib.parse.urlsplit(s)
                u.port
            except ValueError:
                u = None
    if u is None or u.scheme not in ("http", "https") or not u.hostname or "@" in u.netloc or u.query or u.fragment:
        raise WebDAVError(WebDAVError.BAD_ADDRESS) from None
    raw_path = urllib.parse.unquote(u.path or "")
    segs = []
    for part in raw_path.split("/"):
        if not part:
            continue
        clean = _clean_segment(part)
        if clean is None:
            raise WebDAVError(WebDAVError.BAD_ADDRESS) from None
        segs.append(clean)
    base = ("/" + "/".join(segs)) if segs else ""
    return u.scheme.lower(), net.host_of(endpoint.strip()), base


def _when(text):
    """Epoch seconds from an HTTP-date (RFC 7231) or ISO 8601 timestamp, or None."""
    if not text:
        return None
    s = str(text).strip()
    dt = None
    try:
        dt = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError, OverflowError):
        dt = None
    if dt is None:
        try:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except (ValueError, OverflowError):
            dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    at = None
    try:
        at = int(dt.timestamp())
    except (ValueError, OverflowError):
        at = None
    return at if at is not None and 0 < at < offsite.CALENDAR_END else None   # (1 January 1970: how a server without the date says so; past the calendar isn't a date)


def _bytes_words(n):
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} MB"
    if n >= 1024:
        return f"{max(1, round(n / 1024))} KB"
    return f"{n} bytes"


def _refusal(status, is_put=False):
    if status == 401:
        return WebDAVError(WebDAVError.UNAUTHORIZED, status=status)
    if status == 403:
        return WebDAVError(WebDAVError.FORBIDDEN, status=status)
    if status == 404:
        return WebDAVError(WebDAVError.NOT_FOUND, status=status)
    if status == 405:
        return WebDAVError(WebDAVError.METHOD_NOT_ALLOWED, status=status)
    if status == 409:
        return WebDAVError(WebDAVError.CONFLICT, status=status)
    if status == 413:
        return WebDAVError(WebDAVError.TOO_LARGE_THERE, status=status)
    if status == 507:
        return WebDAVError(WebDAVError.INSUFFICIENT_STORAGE, status=status)
    if status in RETRY_STATUS or status >= 500:
        return WebDAVError(WebDAVError.UNAVAILABLE.format(status=status), status=status, retry=status in RETRY_STATUS)
    return WebDAVError(WebDAVError.OTHER.format(status=status), status=status)


def _check_creds(user, password):
    if not (isinstance(user, str) and 1 <= len(user) <= 200 and ":" not in user
            and not any(ord(c) < 32 or ord(c) == 127 for c in user)):
        raise WebDAVError(WebDAVError.NO_SIGN_IN, field="user") from None
    if not offsite._password_ok(password):
        raise WebDAVError(WebDAVError.NO_SIGN_IN, field="password") from None


def _basic_auth(user, password):
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


class _File:
    """A file's first `size` bytes to send, hashed beforehand and re-hashed while streaming."""
    def __init__(self, path, size, sha256):
        self.path, self.size, self.sha256 = path, size, sha256

    def pieces(self):
        h, left = hashlib.sha256(), self.size
        with open(self.path, "rb") as f:
            while left:
                piece = f.read(min(PIECE, left))
                if not piece:
                    raise WebDAVError(WebDAVError.CHANGED) from None
                h.update(piece)
                left -= len(piece)
                if not left and h.hexdigest() != self.sha256:
                    raise WebDAVError(WebDAVError.CHANGED) from None
                yield piece


class Target:
    """A WebDAV folder as an off-site target. Every request goes through net.py under permit."""

    def __init__(self, permit, endpoint, prefix="", user="", password="", limit_kbps=0, stop=None,
                 clock=time.time, sleep=time.sleep, owner=None, dated=True):
        self.scheme, self.host, self.base_path = _endpoint(endpoint)
        _check_creds(user, password)
        self.permit = permit
        self.failed_field = None   # test(): the page's field its failed step is about, or none
        self._user = user
        self._auth = _basic_auth(user, password)
        self._stop, self._clock, self._sleep = stop, clock, sleep
        self._owned, self._dated = owner is not None, dated
        self._tag = (hashlib.sha256(f"sending|{owner}".encode("utf-8")).hexdigest() if owner is not None
                     else secrets.token_hex(32))[:12]
        limit_clock = time.monotonic if clock is time.time else clock
        self._limit = offsite_s3.Limit(int(limit_kbps or 0) * 1024, limit_clock, sleep)
        self.url = f"{self.scheme}://{self.host}/"

        prefix_segs = []
        for part in (prefix or "").strip("/").split("/"):
            if not part:
                continue
            clean = _clean_segment(part)
            if clean is None:
                raise WebDAVError(WebDAVError.BAD_NAME) from None
            prefix_segs.append(clean)
        self.prefix = "/".join(prefix_segs)
        base_segs = [s for s in self.base_path.split("/") if s]
        all_segs = base_segs + prefix_segs
        self.folder_path = ("/" + "/".join(all_segs) + "/") if all_segs else "/"
        self._prefix_segs = prefix_segs
        self._base_segs = base_segs

    def _object_path(self, name):
        clean = _clean_segment(name)
        if clean is None:
            raise WebDAVError(WebDAVError.BAD_NAME) from None
        return self.folder_path + clean

    def _check_stop(self):
        if self._stop is not None and self._stop():
            raise WebDAVError(WebDAVError.STOPPED) from None

    def _ip(self):
        if self.scheme != "http":
            return None
        name = urllib.parse.urlsplit(self.url).hostname
        a = _address_of(name)
        if a is not None:
            if not net.local_address(a):
                raise WebDAVError(WebDAVError.NOT_LOCAL.format(host=self.host), field="endpoint") from None
            return None
        why, ips = None, None
        try:
            ips = net.resolve(self.permit, self.url)
        except net.Errors as e:
            why = net.why(e)
        if why is not None:
            raise WebDAVError(WebDAVError.UNREACHABLE.format(why=why), retry=True, field="endpoint") from None
        if not ips or not all((addr := _address_of(i)) is not None and net.local_address(addr) for i in ips):
            raise WebDAVError(WebDAVError.NOT_LOCAL.format(host=self.host), field="endpoint") from None
        return ips[0]

    def _request(self, method, path, headers=None, body=None, want=(200,), stream=False, progress=None,
                 small=True, is_put_file=False, tries=TRIES, wait=None, stoppable=True):
        for attempt in range(tries):
            if attempt:
                self._sleep(WAITS[attempt - 1])
            try:
                return self._once(method, path, dict(headers or {}), body, want, stream, progress,
                                  small and (wait or 0) <= TIMEOUT and not isinstance(body, _File), is_put_file,
                                  wait, stoppable)
            except WebDAVError as e:
                if not e.retry or attempt == tries - 1:
                    raise

    def _once(self, method, path, headers, body, want, stream, progress, small, is_put_file, wait, stoppable):
        if stoppable:
            self._check_stop()
        ip = self._ip()
        deadline = None
        if self.scheme == "https" and (small or wait is not None):   # (with wait, _await sets the answer's own)
            deadline = time.monotonic() + (SMALL_DEADLINE if small else ANSWER)
        conn = net.connection(self.permit, self.url, ip=ip, timeout=TIMEOUT, deadline=deadline)
        if isinstance(body, _File):
            size = body.size
        else:
            body = bytes(body or b"")
            size = len(body)
        line = _encode_path(path)
        why, resp, sending = None, None, False
        try:
            conn.putrequest(method, line, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", self.host)
            conn.putheader("Authorization", self._auth)
            for k, v in headers.items():
                conn.putheader(k, v)
            if body or method in ("PUT", "PROPFIND"):
                conn.putheader("Content-Length", str(size))
            conn.endheaders()
            sending = True
            self._send(conn, body, size, progress)
            sending = False
            if wait is not None:
                self._await(conn, wait)
            resp = conn.getresponse()
        except net.Errors as e:
            why = net.why(e)
        except BaseException:
            conn.close()
            raise
        if why is not None and sending:
            resp = self._refused_early(conn)
        if why is not None and resp is None:
            conn.close()
            if is_put_file:
                raise WebDAVError(WebDAVError.UPLOAD_FAILED, retry=True) from None
            raise WebDAVError(WebDAVError.UNREACHABLE.format(why=why), retry=True, field="endpoint") from None
        if resp.status not in want:
            _read_most(resp, 4096)
            status = resp.status
            conn.close()
            raise _refusal(status, is_put=is_put_file) from None
        if stream:
            return resp, conn
        raw, too_big = _read_most(resp, XML_MOST)
        status, resp_headers = resp.status, resp.headers
        conn.close()
        if too_big:
            raise WebDAVError(WebDAVError.NOT_WEBDAV, code="too_big" if status == 207 else None, status=status) from None
        return status, resp_headers, raw

    def _await(self, conn, wait):
        """Wait for the answer to begin, up to wait seconds, a second at a time: a stop isn't held up by it."""
        sock = conn.sock
        until, look = time.monotonic() + wait, select.poll()
        if hasattr(sock, "tick"):   # (TLS 1.3's session tickets are readable too: the read itself looks for a stop)
            sock.tick, sock.deadline, sock.wait = self._check_stop, until, wait
            return
        sock.settimeout(wait)
        look.register(sock, select.POLLIN)
        while not (getattr(sock, "pending", int)() or look.poll(1000)):
            self._check_stop()
            if time.monotonic() >= until:
                raise TimeoutError("no answer")

    def _refused_early(self, conn):
        """The answer of a server that refused before it took the whole body (a wrong password, a size limit) and closed
        the connection, or None."""
        resp = None
        try:
            conn.sock.settimeout(EARLY)
            if hasattr(conn.sock, "tick"):   # (net._Until goes by its own)
                conn.sock.deadline, conn.sock.wait = time.monotonic() + EARLY, EARLY
            resp = conn.getresponse()
        except (*net.Errors, AttributeError):   # (nothing said, or the socket is gone)
            resp = None
        return resp if resp is not None and resp.status >= 400 else None

    def _send(self, conn, body, size, progress):
        if not size:
            return
        pieces = body.pieces() if isinstance(body, _File) else (body[i:i + PIECE] for i in range(0, len(body), PIECE))
        done = 0
        for piece in pieces:
            self._check_stop()
            self._limit.take(len(piece), self._check_stop)
            conn.send(piece)
            done += len(piece)
            if progress:
                progress(done, size)

    def _ensure_folder(self):
        """Create missing prefix folders with MKCOL (405 already exists is fine)."""
        cur = list(self._base_segs)
        for seg in self._prefix_segs:
            cur.append(seg)
            p = "/" + "/".join(cur) + "/"
            try:
                self._request("MKCOL", p, want=(200, 201, 204, 405))
            except WebDAVError as e:
                if e.status != 405:
                    raise

    def _temp_name(self):
        return f"sanguity-sending-{self._tag}-{secrets.token_hex(8)}.sge"

    def _discard(self, name):
        """Delete name (a TEMP file, or Test connection's), once, even while stopping; its own failure is ignored
        (abort_stale tries again)."""
        try:
            self._request("DELETE", self._object_path(name), want=(200, 204, 404), tries=1, stoppable=False)
        except (WebDAVError, net.Refused):
            pass

    def _upload(self, name, body, size, over, progress=None):
        """Send body (bytes or a _File) as name: under a TEMP name, its size asked back, then renamed (_place). over:
        whether it takes the place of a file of that name. Each try has a TEMP name of its own, as a proxy may still be
        passing on the one before; one whose answer never came counts when it's there whole."""
        is_file = isinstance(body, _File)
        wait = ANSWER if is_file else TIMEOUT
        attempt, made_folder = 0, False
        while True:
            temp, err, there, keep = self._temp_name(), None, None, False
            try:
                try:
                    self._request("PUT", self._object_path(temp), headers={"Content-Type": "application/octet-stream"},
                                  body=body, want=(200, 201, 204), progress=progress, is_put_file=is_file, tries=1,
                                  wait=wait)
                except WebDAVError as e:
                    err = e
                if err is None:
                    there = self._remote_length(self._object_path(temp))
                    if there != size:
                        raise WebDAVError(WebDAVError.WRONG_SIZE) from None
                elif err.retry:
                    there = self._arrived(temp)
                if there == size:
                    keep = True   # (kept on a stop: the server may be renaming it still)
                    try:
                        self._place(temp, name, size, over, wait)
                    except WebDAVError as e:
                        keep = e.said == WebDAVError.STOPPED
                        raise
                    return
            finally:
                if not keep and not (err is not None and err.status == 401):   # (nothing was stored)
                    self._discard(temp)
            if err.status in (404, 409) and self._prefix_segs and not made_folder:
                self._ensure_folder()
                made_folder = True
                continue
            if not err.retry or attempt == TRIES - 1:
                raise err from None
            self._sleep(WAITS[attempt])
            attempt += 1

    def _arrived(self, temp):
        """The size of a TEMP file whose upload broke off or wasn't answered well, or None. A server that answers this
        with 401 refused the password all along: that's what is said, not the upload."""
        try:
            return self._remote_length(self._object_path(temp), tries=1)
        except WebDAVError as e:
            if e.status == 401:
                raise
        return None

    def _place(self, temp, name, size, over, wait):
        """Rename the whole TEMP file to name. A MOVE that broke off may have been done all the same: then the TEMP
        file is gone and name is whole; else it's tried again."""
        src, dest = self._object_path(temp), self._object_path(name)
        err = None
        for attempt in range(TRIES):
            if attempt:
                self._sleep(WAITS[attempt - 1])
            err = None
            try:
                self._move(src, dest, over, wait)
            except WebDAVError as e:
                err = e
            if err is None:
                break
            if (err.retry or err.status == 404) and self._remote_length(src) is None and self._remote_length(dest) == size:
                err = None
                break
            if not err.retry:
                break
        if err is None and self._remote_length(dest) != size:
            err = WebDAVError(WebDAVError.WRONG_SIZE)
        if err is not None:
            raise err from None

    def _move(self, src, dest, over, wait):
        """One MOVE. The destination is a whole address, as every server takes, then (refused as another server's: 400
        or 502, a server that knows itself by another name than its proxy's) its path alone, as RFC 4918 allows."""
        path = _encode_path(dest)
        err = None
        for to in (f"{self.scheme}://{self.host}{path}", path):
            err = None
            try:
                self._request("MOVE", src, headers={"Destination": to, "Overwrite": "T" if over else "F"},
                              want=(200, 201, 204), tries=1, wait=wait)
            except WebDAVError as e:
                err = e
            if err is None or err.status not in (400, 502):
                break
        if err is None:
            return
        if err.status == 412 and not over:
            raise WebDAVError(WebDAVError.TAKEN, status=412) from None
        if err.status in (403, 405, 501):
            raise WebDAVError(WebDAVError.NO_MOVE.format(status=err.status), status=err.status) from None
        raise err from None

    def write(self, name, data, lock_until=None):
        """Write a small object (the key envelope, Test connection's file) under a name that's free: TAKEN otherwise."""
        payload = bytes(data)
        self._upload(name, payload, len(payload), over=False)

    def read(self, name, most=SMALL_MOST):
        """Read a small object's bytes; WRONG_SIZE for one larger than most."""
        path = self._object_path(name)
        resp, conn = None, None
        gone = False
        try:
            resp, conn = self._request("GET", path, stream=True)
        except WebDAVError as e:
            if e.status == 404:
                gone = True
            else:
                raise
        if gone:
            raise WebDAVError(WebDAVError.GONE, status=404) from None
        try:
            length = resp.getheader("Content-Length")
            if length is not None:
                if not _COUNT.fullmatch(length.strip()):
                    raise WebDAVError(WebDAVError.NOT_WEBDAV, status=resp.status) from None
                n = int(length.strip())
                if most is not None and n > most:
                    raise WebDAVError(WebDAVError.WRONG_SIZE, status=resp.status) from None
                out, _ = _read_most(resp, n)
                if len(out) < n:
                    raise WebDAVError(WebDAVError.SHORT) from None
                return out
            out, too_big = _read_most(resp, most if most is not None else SMALL_MOST, raise_on_error=True)
            if too_big:
                raise WebDAVError(WebDAVError.WRONG_SIZE, status=resp.status) from None
            return out
        finally:
            conn.close()

    def _remote_length(self, path, tries=TRIES):
        """The size the server gives for the file at path; None when it isn't there, or without one."""
        raw = None
        try:
            _, _, raw = self._request("PROPFIND", path,
                                      headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
                                      body=_PROPFIND_SIZE, want=(200, 207), tries=tries)
        except WebDAVError as e:
            if e.status != 404:
                raise
        if raw is None:
            return None
        root = None
        try:
            root = _safe_xml_tree(raw)
        except _Unreadable:
            root = None
        if root is None or _local(root.tag) != "multistatus":
            raise WebDAVError(WebDAVError.NOT_WEBDAV) from None
        for r in _children(root, "response"):
            if not _response_ok(r):
                continue
            href_path = _href_path(_child(r, "href"), self.scheme, self.host)
            if href_path != path:
                continue
            is_dir, size, _ = _entry(r)
            if not is_dir and size is not None:
                return size
        return None

    def put(self, name, path, sha256, progress=None, lock_until=None):
        """Send the sealed copy at path as name (_upload), in the place of one already there."""
        self._object_path(name)   # (BAD_NAME before anything is read)
        h, size = hashlib.sha256(), 0
        with open(path, "rb") as f:
            while piece := f.read(READ_PIECE):
                h.update(piece)
                size += len(piece)
        if h.hexdigest() != sha256:
            raise WebDAVError(WebDAVError.CHANGED) from None
        self._upload(name, _File(path, size, sha256), size, over=True, progress=progress)

    def get(self, name, into, progress=None, most=None):
        """Download name into a new file at into (mode 600); returns its size."""
        obj_path = self._object_path(name)
        resp, conn = None, None
        gone = False
        try:
            resp, conn = self._request("GET", obj_path, stream=True, small=False)
        except WebDAVError as e:
            if e.status == 404:
                gone = True
            else:
                raise
        if gone:
            raise WebDAVError(WebDAVError.GONE, status=404) from None
        try:
            length = resp.getheader("Content-Length")
            expected = None
            if length is not None:
                if not _COUNT.fullmatch(length.strip()):
                    raise WebDAVError(WebDAVError.NOT_WEBDAV, status=resp.status) from None
                expected = int(length.strip())
                if most is not None and expected > most:
                    raise WebDAVError(WebDAVError.WRONG_SIZE, status=resp.status) from None
            fd = os.open(into, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            got, kept = 0, False
            try:
                with os.fdopen(fd, "wb") as f:
                    while True:
                        self._check_stop()
                        if expected is not None and got >= expected:
                            break
                        want = READ_PIECE if expected is None else min(READ_PIECE, expected - got)
                        piece, read_err = None, False
                        try:
                            piece = resp.read(want)
                        except net.Errors:
                            read_err = True
                        if read_err:
                            raise WebDAVError(WebDAVError.SHORT, retry=True) from None
                        if not piece:
                            break
                        got += len(piece)
                        if most is not None and got > most:
                            raise WebDAVError(WebDAVError.WRONG_SIZE, status=resp.status) from None
                        f.write(piece)
                        if progress:
                            progress(got, expected if expected is not None else got)
                if expected is not None and got < expected:
                    raise WebDAVError(WebDAVError.SHORT) from None
                kept = True
            finally:
                if not kept:
                    try:
                        os.remove(into)
                    except FileNotFoundError:
                        pass
            return got
        finally:
            conn.close()

    def list(self):
        """Every file directly in the folder (collections and subfolders ignored): [{"name", "size", "at"}], sorted. The
        listing is whole or WebDAVError, as S3's: LIST_INCOMPLETE unless the folder's own entry is there and every
        entry of ours in it was given with its size (a 207 can hold refused ones, and RFC 4918 says a list cut short by a
        507 for the folder); LIST_TOO_MANY past XML_MOST; NO_DATE for a copy or a key envelope without a date it can be
        told old by. When recovering (dated False), those of ours refused or undated don't stop the rest."""
        raw, many = None, False
        try:
            _, _, raw = self._request("PROPFIND", self.folder_path,
                                      headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                                      body=_PROPFIND_LIST, want=(200, 207))
        except WebDAVError as e:
            many = e.code == "too_big"
            if not many:
                raise
        if many:
            raise WebDAVError(WebDAVError.LIST_TOO_MANY)
        root = None
        try:
            root = _safe_xml_tree(raw)
        except _Unreadable:
            root = None
        if root is None or _local(root.tag) != "multistatus":
            raise WebDAVError(WebDAVError.NOT_WEBDAV) from None
        found, folder, whole = {}, self.folder_path, False
        for r in _children(root, "response"):
            href_path = _href_path(_child(r, "href"), self.scheme, self.host)
            if href_path is None:   # (which file it's about can't be told)
                raise WebDAVError(WebDAVError.LIST_INCOMPLETE)
            is_folder = href_path in (folder, folder.rstrip("/"))
            rel = href_path[len(folder):] if href_path.startswith(folder) else ""
            if not is_folder and (not rel or "/" in rel.rstrip("/")):   # (not directly in the folder)
                continue
            is_dir, size, at = _entry(r)
            if not is_folder and not is_dir and (not _response_ok(r) or size is None) and not (
                    self._dated and any(p.fullmatch(rel) for p in (offsite.NAME, offsite.ENVELOPE))):
                continue   # (not one of ours: it changes nothing; recovering, the others can still be brought back)
            if not _response_ok(r) or (is_folder and not is_dir):
                raise WebDAVError(WebDAVError.LIST_INCOMPLETE)
            if is_folder:
                whole = True
            if is_dir or rel.endswith("/"):
                continue
            if size is None:
                raise WebDAVError(WebDAVError.LIST_INCOMPLETE)
            if _clean_segment(rel) is None:   # (never one of ours)
                continue
            if at is None and self._dated and (offsite.NAME.fullmatch(rel) or offsite.ENVELOPE.fullmatch(rel)):
                raise WebDAVError(WebDAVError.NO_DATE)
            found[rel] = {"name": rel, "size": size, "at": at}
        if not whole:
            raise WebDAVError(WebDAVError.LIST_INCOMPLETE)
        return [found[n] for n in sorted(found)]

    def delete(self, name):
        """Delete name; one already gone (404) is fine. NO_DELETE on 403."""
        path = self._object_path(name)
        refused = None
        try:
            self._request("DELETE", path, want=(200, 204, 404))
        except WebDAVError as e:
            if e.status == 403:
                refused = WebDAVError(WebDAVError.NO_DELETE, status=403)
            else:
                raise
        if refused is not None:
            raise refused from None

    def quota(self):
        """Optional RFC 4331 quota info: {"available": int|None, "used": int|None} or None."""
        raw = None
        try:
            _, _, raw = self._request("PROPFIND", self.folder_path,
                                      headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
                                      body=_PROPFIND_QUOTA, want=(200, 207))
        except (WebDAVError, net.Refused):
            return None
        root = None
        try:
            root = _safe_xml_tree(raw)
        except _Unreadable:
            return None
        if _local(root.tag) != "multistatus":
            return None
        avail = used = None
        for r in _children(root, "response"):
            for prop in _ok_props(r):
                a = _child(prop, "quota-available-bytes")
                if a is not None and _SIGNED_INT.fullmatch((a.text or "").strip()):
                    v = int(a.text.strip())
                    if v >= 0:
                        avail = v
                u = _child(prop, "quota-used-bytes")
                if u is not None and _SIGNED_INT.fullmatch((u.text or "").strip()):
                    v = int(u.text.strip())
                    if v >= 0:
                        used = v
        if avail is None and used is None:
            return None
        return {"available": avail, "used": used}

    def lock_on(self):
        return False

    def abort_stale(self):
        """Delete the TEMP files a stop left: this install's own (one run at a time, so none is on its way), and any
        other's STALE old by the server's date; one without a date stays. Returns how many."""
        old, n = self._clock() - STALE, 0
        for i in self.list():
            m = TEMP.fullmatch(i["name"])
            if m and ((self._owned and m.group(1) == self._tag) or (i["at"] is not None and i["at"] < old)):
                self._discard(i["name"])
                n += 1
        return n

    def test(self, deletes="sanguity", lock_days=0):
        """Test connection: write (and rename, _upload), list, read back, delete (skipped in 'storage' mode), then check
        quota properties."""
        name = f"sanguity-test-{secrets.token_hex(8)}.txt"
        steps, left = [], False

        def step(what, ok, said):
            steps.append({"step": what, "ok": ok, "said": said})
            return ok

        current = "write"
        try:
            self.write(name, TEST_BODY)
            left = deletes != "storage"
            step("write", True, f"Wrote a test file and renamed it to {name}.")
            current = "list"
            mine = [x for x in self.list() if x["name"] == name]
            there = bool(mine)
            if there and mine[0]["at"] is None:
                raise WebDAVError(WebDAVError.NO_DATE)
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
            current = "quota"
            q = self.quota()
            if q is None:
                step("quota", True, "The server didn't report free space.")
            elif q["available"] is not None and q["used"] is not None:
                step("quota", True, f"Free space: {_bytes_words(q['available'])} available ({_bytes_words(q['used'])} used).")
            elif q["available"] is not None:
                step("quota", True, f"Free space: {_bytes_words(q['available'])} available.")
            else:
                step("quota", True, f"Space used: {_bytes_words(q['used'])}.")
        except (WebDAVError, net.Refused) as e:
            self.failed_field = getattr(e, "field", None)
            step(current, False, str(e))
        finally:
            if left:
                self._discard(name)
        return steps
