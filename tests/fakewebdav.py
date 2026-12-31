"""A fake WebDAV server for the off-site tests (#156, slice 7: tests/test_offsite_webdav.py and tests/browser_check.py).

Standard library only, and nothing from server/: implements enough of RFC 4918 / RFC 4331 (MKCOL, PROPFIND, PUT, GET,
DELETE, MOVE, Basic auth, quota properties) on 127.0.0.1 for testing server/offsite_webdav.py, offsite_jobs.py,
routes_offsite.py and offsite_recover.py.

It is a plain server, not a kind one: a PUT is written in place as it arrives (what came of one cut short is there, over
what was), and the faults below are what servers do: list part of a folder, give no dates, refuse a MOVE or die in it.
One thing is kinder than a real server: a DELETE comes after what was sent before it on other connections (_after_earlier),
so a test's answer doesn't hang on which thread gets the processor first.
"""
import base64, email.utils, posixpath, socket, ssl, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

USER = "alice"
PASSWORD = "zq7-fictional-app-password-00000"
ROOT_PATH = "/remote.php/dav/files/alice"


def _norm_dir(path):
    p = posixpath.normpath("/" + (path or "").lstrip("/"))
    return p if p.endswith("/") else p + "/"


def _norm_path(path):
    if path.endswith("/"):
        return _norm_dir(path)
    return posixpath.normpath("/" + (path or "").lstrip("/"))


def _http_date(t):
    return email.utils.formatdate(t, usegmt=True)


class FakeWebDAV:
    """An in-process WebDAV server on 127.0.0.1.

    Attributes for assertions:
      fake.url       base folder URL (http://127.0.0.1:<port><root_path>)
      fake.host      127.0.0.1:<port>
      fake.port      assigned TCP port
      fake.items     {full_path: {"data": bytes, "at": float}}
      fake.dirs      set of directory paths ending with "/"
      fake.requests  [(method, path, depth, status)] (never stores Authorization or password)

    Fault injection:
      fake.fail(method, status, times=1, path_contains=None)
      fake.doctype_next = True           # next PROPFIND includes <!DOCTYPE ... <!ENTITY xxe ...>>
      fake.entity_next = True            # next PROPFIND includes nested entity expansion (billion laughs)
      fake.huge_next = True              # next PROPFIND returns > 1 MiB XML
      fake.bad_xml_next = True           # next PROPFIND returns malformed XML
      fake.truncate_next_get = True      # next GET sends fewer bytes than Content-Length
      fake.chunked_next_get = True       # next GET omits Content-Length and sends chunked encoding
      fake.wrong_length_next_propfind = True  # next PROPFIND Depth: 0 lies about getcontentlength
      fake.drop_put_next = True          # next PUT closes socket mid-body / before response
      fake.cut_put = (part, status) | None   # a PUT to a path with part in it: half the body is stored in place, then
                                         # status is answered (507: the disk is full), or with 0 the connection drops
      fake.put_wait = 0                  # seconds between a PUT's whole body and its answer
      fake.lose_put_answer = 0           # so many PUTs are stored whole, then the connection drops unanswered
      fake.refuse_put_early = None       # a status answered to a PUT before its body is read, the connection then closed
      fake.refuse_move = None            # a status every MOVE is refused with (405: the server has none)
      fake.drop_move = []                # one entry per MOVE, the connection dropped each time: "before" (nothing done),
                                         # "after" (done), "deleted" (the destination deleted first, as RFC 4918 has it,
                                         # and no more), "half" (half copied to the destination, the source still there)
      fake.move_host = None              # an absolute Destination with another host is refused (502), as behind a proxy
      fake.no_dates = False              # PROPFIND leaves getlastmodified out
      fake.date_text = None              # what every getlastmodified says instead
      fake.list_as = None                # what a Depth: 1 PROPFIND answers: "empty" (no response at all), "folder-507"
                                         # (the folder alone, 507: how RFC 4918 says it was cut short), "tail-507" (the
                                         # first file, and the folder 507), "no-folder" (its own entry left out),
                                         # "child-403" (each file's entry refused), "no-size" (files without a length)
      fake.refused_entries = ()          # names whose own entry in a Depth: 1 PROPFIND is a 403
      fake.quota = (avail, used) | None  # RFC 4331 quota properties returned on PROPFIND Depth: 0
      fake.full_href = False             # return absolute URLs in <d:href> instead of paths
      fake.require_mkcol = False         # reject PUT with 409 if parent dir wasn't created via MKCOL
    """

    def __init__(self, user=USER, password=PASSWORD, root_path=ROOT_PATH, quota=(50 * 1024**3, 1024**3),
                 require_mkcol=False):
        self.user, self.password = user, password
        self.root_path = root_path.rstrip("/")
        self.quota = quota
        self.require_mkcol = require_mkcol
        self.items = {}
        self.dirs = {_norm_dir("/"), _norm_dir(self.root_path)}
        self.requests = []
        self.faults = []
        self.doctype_next = False
        self.entity_next = False
        self.huge_next = False
        self.bad_xml_next = False
        self.truncate_next_get = False
        self.chunked_next_get = False
        self.wrong_length_next_propfind = False
        self.drop_put_next = False
        self.drop_put_left = 0
        self.cut_put = None
        self.put_wait = 0
        self.lose_put_answer = 0
        self.refuse_put_early = None
        self.refuse_move = None
        self.drop_move = []
        self.move_host = None
        self.no_dates = False
        self.date_text = None
        self.list_as = None
        self.refused_entries = ()
        self.full_href = False
        self.saw_secret_in_body = False
        self.clock = time.time
        self._lock = threading.Lock()
        self._read = threading.Condition(self._lock)
        self._coming = {}   # {a connection's address: its number}, from its being accepted until its request is read and done
        self._accepted = 0
        self.server = None
        self.host = ""
        self.port = 0
        self.url = ""

    def start(self, cert=None, tls=None):
        """cert: (certificate file, key file) to answer over HTTPS, at most the ssl.TLSVersion tls."""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_PROPFIND(self):
                fake._handle(self, "PROPFIND")

            def do_MKCOL(self):
                fake._handle(self, "MKCOL")

            def do_PUT(self):
                fake._handle(self, "PUT")

            def do_GET(self):
                fake._handle(self, "GET")

            def do_DELETE(self):
                fake._handle(self, "DELETE")

            def do_MOVE(self):
                fake._handle(self, "MOVE")

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def process_request(self, request, client_address):
                with fake._lock:   # (in the one thread that accepts: the numbers are the order they came in)
                    fake._accepted += 1
                    fake._coming[client_address] = fake._accepted
                super().process_request(request, client_address)

            def process_request_thread(self, request, client_address):
                try:
                    super().process_request_thread(request, client_address)
                finally:
                    fake._done(client_address)

            def handle_error(self, request, client_address):
                if not isinstance(sys.exc_info()[1], ConnectionError):
                    super().handle_error(request, client_address)

        self.server = Server(("127.0.0.1", 0), Handler)
        if cert:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*cert)
            ctx.maximum_version = tls or ssl.TLSVersion.MAXIMUM_SUPPORTED
            self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        self.host = f"127.0.0.1:{self.port}"
        self.url = f"{'https' if cert else 'http'}://{self.host}{self.root_path}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self._thread.join(timeout=5)
            self.server = None

    def fail(self, method, status, times=1, path_contains=None):
        with self._lock:
            self.faults.append([method.upper(), status, times, path_contains])

    def put_object(self, rel_path, data, at=None):
        full = _norm_path(self.root_path + "/" + rel_path.lstrip("/"))
        parent = _norm_dir(posixpath.dirname(full))
        with self._lock:
            self.dirs.add(parent)
            self.items[full] = {"data": bytes(data), "at": float(self.clock() if at is None else at)}

    def stored(self, rel_path):
        full = _norm_path(self.root_path + "/" + rel_path.lstrip("/"))
        with self._lock:
            return self.items[full]["data"]

    def keys(self, prefix=""):
        base = _norm_dir(self.root_path + ("/" + prefix.strip("/") if prefix.strip("/") else ""))
        with self._lock:
            return sorted(p[len(base):] for p in self.items if p.startswith(base))

    def _auth_ok(self, handler):
        hdr = handler.headers.get("Authorization") or ""
        if not hdr.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(hdr[6:].strip().encode("ascii"), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return False
        return raw == f"{self.user}:{self.password}"

    def _take_fault(self, method, path):
        with self._lock:
            for f in self.faults:
                if f[0] == method and f[2] > 0 and (f[3] is None or f[3] in path):
                    f[2] -= 1
                    return f[1]
        return None

    def _send(self, handler, status, body=b"", content_type="text/plain", extra=None):
        handler.send_response(status)
        if content_type:
            handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Connection", "close")
        for k, v in (extra or {}).items():
            handler.send_header(k, str(v))
        handler.end_headers()
        if body:
            handler.wfile.write(body)

    def _href(self, path):
        encoded = "/".join(urllib.parse.quote(seg, safe="-_.~") for seg in path.split("/"))
        if self.full_href:
            return f"http://{self.host}{encoded}"
        return encoded

    def _read_body(self, handler):
        length = handler.headers.get("Content-Length")
        if length is None:
            return b""
        return handler.rfile.read(int(length))

    def _handle(self, handler, method):
        raw_path = urllib.parse.urlsplit(handler.path).path
        path = _norm_path(urllib.parse.unquote(raw_path))
        depth = handler.headers.get("Depth")
        status = 500
        with self._lock:
            idx = len(self.requests)
            self.requests.append((method, path, depth, None))
        try:
            if not self._auth_ok(handler):
                status = 401
                self._send(handler, 401, b"unauthorized", extra={"WWW-Authenticate": 'Basic realm="WebDAV"'})
                return
            if method == "PUT" and self.refuse_put_early:
                status = self.refuse_put_early
                self._send(handler, status, b"refused")
                self._drop(handler)
                return
            fault = self._take_fault(method, path)
            if fault is not None:
                self._read_body(handler)
                status = fault
                self._send(handler, fault, f"fault {fault}".encode("utf-8"))
                return
            if method == "MKCOL":
                status = self._mkcol(handler, path)
            elif method == "PROPFIND":
                status = self._propfind(handler, path, depth or "1")
            elif method == "PUT":
                status = self._put(handler, path)
            elif method == "GET":
                status = self._get(handler, path)
            elif method == "DELETE":
                status = self._delete(handler, path)
            elif method == "MOVE":
                status = self._move(handler, path)
            else:
                status = 405
                self._send(handler, 405, b"method not allowed")
        finally:
            with self._lock:
                self.requests[idx] = (method, path, depth, status)

    def _mkcol(self, handler, path):
        self._read_body(handler)
        d = _norm_dir(path)
        parent = _norm_dir(posixpath.dirname(d.rstrip("/")))
        with self._lock:
            if d in self.dirs:
                self._send(handler, 405, b"already exists")
                return 405
            if self.require_mkcol and parent not in self.dirs:
                self._send(handler, 409, b"missing parent")
                return 409
            self.dirs.add(d)
        self._send(handler, 201, b"")
        return 201

    def _done(self, address):
        with self._read:
            self._coming.pop(address, None)
            self._read.notify_all()

    def _after_earlier(self, handler, longest=10):
        """Wait until what came on the connections accepted before this one is read and done: a PUT cut short is stored when
        its thread gets to it, which on a busy computer can be after the DELETE the app sends next."""
        with self._read:
            mine = self._coming.get(handler.client_address, 0)
            self._read.wait_for(lambda: not any(n < mine for n in self._coming.values()), longest)

    def _put(self, handler, path):
        if self.drop_put_next or self.drop_put_left > 0:
            if self.drop_put_left > 0:
                self.drop_put_left -= 1
            else:
                self.drop_put_next = False
            handler.connection.close()
            return 0
        said = int(handler.headers.get("Content-Length") or 0)
        cut = self.cut_put if self.cut_put and self.cut_put[0] in path else None
        body = self._read_body(handler)   # (short, when the other end went away)
        parent = _norm_dir(posixpath.dirname(path))
        with self._lock:
            if self.require_mkcol and parent not in self.dirs:
                self._send(handler, 409, b"missing collection")
                return 409
            self.dirs.add(parent)
            self.items[path] = {"data": body[:said // 2] if cut else body, "at": float(self.clock())}
        self._done(handler.client_address)   # (stored; its answer may take its time)
        if cut and cut[1]:
            self._send(handler, cut[1], b"no room")
            return cut[1]
        lost = self.lose_put_answer > 0
        if cut or lost or len(body) < said:
            self.lose_put_answer -= lost
            self._drop(handler)
            return 0
        if self.put_wait:
            time.sleep(self.put_wait)
        self._send(handler, 201, b"")
        return 201

    def _drop(self, handler):
        handler.close_connection = True
        try:
            handler.connection.shutdown(socket.SHUT_RDWR)
        except OSError:   # (gone already)
            pass

    def _move(self, handler, path):
        self._read_body(handler)
        if self.refuse_move:
            self._send(handler, self.refuse_move, b"no MOVE here")
            return self.refuse_move
        to = urllib.parse.urlsplit(handler.headers.get("Destination") or "")
        if to.netloc and to.netloc != (self.move_host or self.host):
            self._send(handler, 502, b"another server's")
            return 502
        dest = _norm_path(urllib.parse.unquote(to.path))
        how = self.drop_move.pop(0) if self.drop_move else None
        with self._lock:
            item = self.items.get(path)
            if item is None:
                status = 404
            elif dest == path:
                status = 403
            elif dest in self.items and (handler.headers.get("Overwrite") or "T").upper() == "F":
                status = 412
            else:
                status = 204 if dest in self.items else 201
                if how != "before":
                    self.items.pop(dest, None)
                if how == "half":
                    self.items[dest] = {"data": item["data"][:len(item["data"]) // 2], "at": float(self.clock())}
                elif how in (None, "after"):
                    self.items[dest] = self.items.pop(path)
        if how:
            self._drop(handler)
            return 0
        self._send(handler, status, b"")
        return status

    def _get(self, handler, path):
        with self._lock:
            item = self.items.get(path)
        if item is None:
            self._send(handler, 404, b"not found")
            return 404
        data = item["data"]
        if self.chunked_next_get:
            self.chunked_next_get = False
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.send_header("Connection", "close")
            handler.end_headers()
            mid = len(data) // 2
            for part in (data[:mid], data[mid:]):
                if part:
                    handler.wfile.write(f"{len(part):x}\r\n".encode("ascii") + part + b"\r\n")
            handler.wfile.write(b"0\r\n\r\n")
            return 200
        if self.truncate_next_get:
            self.truncate_next_get = False
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream")
            handler.send_header("Content-Length", str(len(data)))
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.wfile.write(data[:max(0, len(data) - 1)])
            return 200
        self._send(handler, 200, data, content_type="application/octet-stream",
                   extra={"Last-Modified": _http_date(item["at"])})
        return 200

    def _delete(self, handler, path):
        self._after_earlier(handler)
        with self._lock:
            existed = self.items.pop(path, None) is not None
        if not existed:
            self._send(handler, 404, b"not found")
            return 404
        self._send(handler, 204, b"")
        return 204

    def _resp_dir(self, d, include_quota=False):
        q = ""
        if include_quota and self.quota is not None:
            avail, used = self.quota
            if avail is not None:
                q += f"<d:quota-available-bytes>{avail}</d:quota-available-bytes>"
            if used is not None:
                q += f"<d:quota-used-bytes>{used}</d:quota-used-bytes>"
        return (f"<d:response><d:href>{escape(self._href(d))}</d:href>"
                f"<d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype>{q}</d:prop>"
                f"<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")

    def _resp_file(self, p, item, wrong_len=False):
        size = len(item["data"]) + (7 if wrong_len else 0)
        length = "" if self.list_as == "no-size" else f"<d:getcontentlength>{size}</d:getcontentlength>"
        date = "" if self.no_dates else (
            f"<d:getlastmodified>{escape(self.date_text or _http_date(item['at']))}</d:getlastmodified>")
        return (f"<d:response><d:href>{escape(self._href(p))}</d:href>"
                f"<d:propstat><d:prop><d:resourcetype/>{length}{date}</d:prop>"
                f"<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")

    def _refused(self, p, status):
        return (f"<d:response><d:href>{escape(self._href(p))}</d:href>"
                f"<d:status>HTTP/1.1 {status} Refused</d:status></d:response>")

    def _propfind(self, handler, path, depth):
        self._read_body(handler)
        if self.doctype_next:
            self.doctype_next = False
            xml = (b'<?xml version="1.0" encoding="utf-8"?>'
                   b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
                   b'<d:multistatus xmlns:d="DAV:"><d:response><d:href>&xxe;</d:href></d:response></d:multistatus>')
            self._send(handler, 207, xml, content_type="application/xml; charset=utf-8")
            return 207
        if self.entity_next:
            self.entity_next = False
            xml = (b'<?xml version="1.0" encoding="utf-8"?>'
                   b'<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>'
                   b'<d:multistatus xmlns:d="DAV:"><d:response><d:href>&lol2;</d:href></d:response></d:multistatus>')
            self._send(handler, 207, xml, content_type="application/xml; charset=utf-8")
            return 207
        if self.huge_next:
            self.huge_next = False
            xml = (b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
                   + b'<!--' + b'x' * (2 << 20) + b'-->'
                   + b'</d:multistatus>')
            self._send(handler, 207, xml, content_type="application/xml; charset=utf-8")
            return 207
        if self.bad_xml_next:
            self.bad_xml_next = False
            self._send(handler, 207, b"<d:multistatus><broken", content_type="application/xml; charset=utf-8")
            return 207

        d = _norm_dir(path)
        wrong = False
        if depth == "0" and self.wrong_length_next_propfind:
            self.wrong_length_next_propfind = False
            wrong = True
        with self._lock:
            if path in self.items:
                parts = [self._resp_file(path, self.items[path], wrong_len=wrong)]
            elif d in self.dirs or any(p.startswith(d) for p in self.items):
                parts = [self._resp_dir(d, include_quota=(depth == "0"))]
                if depth != "0":
                    for sub in sorted(self.dirs):
                        if sub != d and sub.startswith(d) and "/" not in sub[len(d):].rstrip("/"):
                            parts.append(self._resp_dir(sub))
                    for p in sorted(self.items):
                        if p.startswith(d) and "/" not in p[len(d):]:
                            parts.append(self._refused(p, 403) if self.list_as == "child-403" or p[len(d):] in self.refused_entries else
                                         self._resp_file(p, self.items[p]))
                    parts = {"empty": [], "folder-507": [self._refused(d, 507)], "no-folder": parts[1:],
                             "tail-507": [*parts[:2], self._refused(d, 507)]}.get(self.list_as, parts)
            else:
                self._send(handler, 404, b"not found")
                return 404
        xml = ('<?xml version="1.0" encoding="utf-8"?>'
               '<d:multistatus xmlns:d="DAV:">' + "".join(parts) + '</d:multistatus>').encode("utf-8")
        self._send(handler, 207, xml, content_type="application/xml; charset=utf-8")
        return 207
