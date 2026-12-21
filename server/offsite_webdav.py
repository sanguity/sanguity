"""Off-site backups (#156), slice 7: a WebDAV folder as an off-site target (Nextcloud, ownCloud, a NAS, a Storage Box...).
The only code that talks WebDAV.

It imports no network module: every request gets a new connection from net.connection (the one way out, server/net.py)
under the permit it is given (offsite_jobs.permit: the server's host alone, read again before each request), and
http.client's connection methods are called on that object. https:// is required except when every address the host has
is on the local network (net.local_address), and the request is then connected to the address checked, never looked up
again (as offsite_s3._ip and notify._local_only do).

  Target(permit, endpoint, prefix="", user="", password="", limit_kbps=0, stop=None, clock=time.time, sleep=time.sleep)
    .write(name, data, lock_until=None)       a small object (the key envelope, Test connection's file)
    .read(name, most=SMALL_MOST) -> bytes
    .put(name, path, sha256, progress=None, lock_until=None)   a sealed copy streamed as one PUT with Content-Length,
                                              verified afterwards by PROPFIND getcontentlength
    .get(name, into, progress=None, most=None) -> its size   into a file made new (mode 600)
    .list() -> [{"name", "size", "at"}]       direct child files in the folder (collections and subfolders skipped)
    .delete(name)                             (one already gone is fine)
    .quota() -> {"available", "used"} | None  WebDAV quota properties (RFC 4331), when returned
    .lock_on() -> False                       WebDAV targets have no S3 object lock
    .abort_stale() -> 0                       WebDAV targets have no multipart uploads
    .test(deletes="sanguity", lock_days=0) -> [{"step", "ok", "said"}]   Test connection
  WebDAVError: .said, one of its sentences and the whole message; .code (or None), .status (HTTP status or None), .retry

XML parsing refuses any DOCTYPE, ENTITY, unparsed entity or notation declaration via expat (and disables parameter
entity parsing) and caps answers at XML_MOST bytes before parsing with xml.etree.ElementTree. Errors never carry server
bodies, headers, usernames or passwords, and no exception raised here carries another in its __context__.
"""
import base64, datetime, email.utils, hashlib, ipaddress, os, re, secrets, time, urllib.parse
from xml.etree import ElementTree as ET
from xml.parsers import expat

from . import net, offsite, offsite_s3

TIMEOUT, XML_MOST, SMALL_MOST = 60, 1 << 20, 1 << 16
TRIES, WAITS = 3, (2, 8)
PIECE, READ_PIECE = 64 << 10, 1 << 20
SMALL_DEADLINE = 120
RETRY_STATUS = frozenset({500, 502, 503, 504})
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
    NO_DELETE = ("The WebDAV server refused to delete an old copy (403). Choose “My storage does” under who deletes old "
                 "copies, or give the account delete permission.")
    GONE = "That copy isn't at the WebDAV server any more."
    STOPPED = "Stopped: the app is stopping."

    def __init__(self, said, code=None, status=None, retry=False):
        super().__init__(said)
        self.said, self.code, self.status, self.retry = said, code, status, retry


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
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return int(dt.timestamp())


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
        raise WebDAVError(WebDAVError.NO_SIGN_IN) from None
    if not offsite._password_ok(password):
        raise WebDAVError(WebDAVError.NO_SIGN_IN) from None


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
                 clock=time.time, sleep=time.sleep):
        self.scheme, self.host, self.base_path = _endpoint(endpoint)
        _check_creds(user, password)
        self.permit = permit
        self._user = user
        self._auth = _basic_auth(user, password)
        self._stop, self._clock, self._sleep = stop, clock, sleep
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
                raise WebDAVError(WebDAVError.NOT_LOCAL.format(host=self.host)) from None
            return None
        why, ips = None, None
        try:
            ips = net.resolve(self.permit, self.url)
        except net.Errors as e:
            why = net.why(e)
        if why is not None:
            raise WebDAVError(WebDAVError.UNREACHABLE.format(why=why), retry=True) from None
        if not ips or not all((addr := _address_of(i)) is not None and net.local_address(addr) for i in ips):
            raise WebDAVError(WebDAVError.NOT_LOCAL.format(host=self.host)) from None
        return ips[0]

    def _request(self, method, path, headers=None, body=None, want=(200,), stream=False, progress=None,
                 small=True, is_put_file=False):
        for attempt in range(TRIES):
            if attempt:
                self._sleep(WAITS[attempt - 1])
            try:
                return self._once(method, path, dict(headers or {}), body, want, stream, progress,
                                  small and not isinstance(body, _File), is_put_file)
            except WebDAVError as e:
                if not e.retry or attempt == TRIES - 1:
                    if is_put_file and e.retry and e.status is None:
                        raise WebDAVError(WebDAVError.UPLOAD_FAILED) from None
                    raise

    def _once(self, method, path, headers, body, want, stream, progress, small, is_put_file):
        self._check_stop()
        ip = self._ip()
        deadline = time.monotonic() + SMALL_DEADLINE if small and self.scheme == "https" else None
        conn = net.connection(self.permit, self.url, ip=ip, timeout=TIMEOUT, deadline=deadline)
        if isinstance(body, _File):
            size = body.size
        else:
            body = bytes(body or b"")
            size = len(body)
        line = _encode_path(path)
        why, resp = None, None
        try:
            conn.putrequest(method, line, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", self.host)
            conn.putheader("Authorization", self._auth)
            for k, v in headers.items():
                conn.putheader(k, v)
            if body or method in ("PUT", "PROPFIND"):
                conn.putheader("Content-Length", str(size))
            conn.endheaders()
            self._send(conn, body, size, progress)
            resp = conn.getresponse()
        except net.Errors as e:
            why = net.why(e)
        except BaseException:
            conn.close()
            raise
        if why is not None:
            conn.close()
            if is_put_file:
                raise WebDAVError(WebDAVError.UPLOAD_FAILED, retry=True) from None
            raise WebDAVError(WebDAVError.UNREACHABLE.format(why=why), retry=True) from None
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
            raise WebDAVError(WebDAVError.NOT_WEBDAV, status=status) from None
        return status, resp_headers, raw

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

    def write(self, name, data, lock_until=None):
        """Write a small object (the key envelope, Test connection's file)."""
        path = self._object_path(name)
        payload = bytes(data)
        retry_mkcol = False
        try:
            self._request("PUT", path, headers={"Content-Type": "application/octet-stream"},
                          body=payload, want=(200, 201, 204))
        except WebDAVError as e:
            if e.status in (404, 409) and self._prefix_segs:
                retry_mkcol = True
            else:
                raise
        if retry_mkcol:
            self._ensure_folder()
            self._request("PUT", path, headers={"Content-Type": "application/octet-stream"},
                          body=payload, want=(200, 201, 204))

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

    def _remote_length(self, path):
        _, _, raw = self._request("PROPFIND", path,
                                  headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
                                  body=_PROPFIND_SIZE, want=(200, 207))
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
            is_dir, size = False, None
            for prop in _ok_props(r):
                rt = _child(prop, "resourcetype")
                if rt is not None and _child(rt, "collection") is not None:
                    is_dir = True
                el = _child(prop, "getcontentlength")
                if el is not None and _COUNT.fullmatch((el.text or "").strip()):
                    size = int(el.text.strip())
            if not is_dir and size is not None:
                return size
        return None

    def put(self, name, path, sha256, progress=None, lock_until=None):
        """Stream the sealed copy at path as name with Content-Length, then verify getcontentlength via PROPFIND."""
        obj_path = self._object_path(name)
        h, size = hashlib.sha256(), 0
        with open(path, "rb") as f:
            while piece := f.read(READ_PIECE):
                h.update(piece)
                size += len(piece)
        if h.hexdigest() != sha256:
            raise WebDAVError(WebDAVError.CHANGED) from None
        body = _File(path, size, sha256)
        retry_mkcol = False
        try:
            self._request("PUT", obj_path, headers={"Content-Type": "application/octet-stream"},
                          body=body, want=(200, 201, 204), progress=progress, is_put_file=True)
        except WebDAVError as e:
            if e.status in (404, 409) and self._prefix_segs:
                retry_mkcol = True
            else:
                raise
        if retry_mkcol:
            self._ensure_folder()
            self._request("PUT", obj_path, headers={"Content-Type": "application/octet-stream"},
                          body=_File(path, size, sha256), want=(200, 201, 204), progress=progress, is_put_file=True)
        got_size = self._remote_length(obj_path)
        if got_size != size:
            raise WebDAVError(WebDAVError.WRONG_SIZE) from None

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
        """Every file directly in the folder (collections and subfolders ignored): [{"name", "size", "at"}], sorted."""
        _, _, raw = self._request("PROPFIND", self.folder_path,
                                  headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                                  body=_PROPFIND_LIST, want=(200, 207))
        root = None
        try:
            root = _safe_xml_tree(raw)
        except _Unreadable:
            root = None
        if root is None or _local(root.tag) != "multistatus":
            raise WebDAVError(WebDAVError.NOT_WEBDAV) from None
        found = {}
        folder = self.folder_path
        folder_no_slash = folder.rstrip("/")
        for r in _children(root, "response"):
            if not _response_ok(r):
                continue
            href_path = _href_path(_child(r, "href"), self.scheme, self.host)
            if href_path is None or href_path == folder or href_path == folder_no_slash:
                continue
            if not href_path.startswith(folder):
                continue
            rel = href_path[len(folder):]
            if _clean_segment(rel) is None:
                continue
            is_dir, size, at = False, None, None
            for prop in _ok_props(r):
                rt = _child(prop, "resourcetype")
                if rt is not None and _child(rt, "collection") is not None:
                    is_dir = True
                cl = _child(prop, "getcontentlength")
                if cl is not None and _COUNT.fullmatch((cl.text or "").strip()):
                    size = int(cl.text.strip())
                lm = _child(prop, "getlastmodified")
                if lm is not None and lm.text:
                    at = _when(lm.text)
            if is_dir or size is None:
                continue
            found[rel] = {"name": rel, "size": size, "at": at if at is not None else int(self._clock())}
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
        return 0

    def test(self, deletes="sanguity", lock_days=0):
        """Test connection: write, list, read back, delete (skipped in 'storage' mode), then check quota properties."""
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
            step(current, False, str(e))
        finally:
            if left:
                try:
                    self.delete(name)
                except (WebDAVError, net.Refused):
                    pass
        return steps
