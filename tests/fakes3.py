"""A fake S3-compatible storage for the off-site tests (#156, tests/test_offsite_s3.py and tests/test_offsite_jobs.py).

Standard library only, and nothing from server/: its signature check is written apart, from AWS's description of
SigV4 (tests/test_offsite_s3.py pins it to AWS's own examples), so the server's signing is checked against something
that isn't itself.
"""
import base64, calendar, hashlib, hmac, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.etree import ElementTree
from xml.sax.saxutils import escape

ACCESS_KEY_ID = "ZQ7FICTIONALKEYID000"
SECRET = "zq7FictionalSecretKey/ForTestsOnly000000"   # fictional, 40 characters
REGION, BUCKET = "us-west-004", "my-sanguity"


def _encode(text):
    """URI-encode as AWS describes it: unreserved characters (A-Z, a-z, 0-9, '-', '.', '_', '~') kept, every other
    byte of the UTF-8 as %XY with upper-case hex."""
    out = []
    for b in text.encode("utf-8"):
        c = chr(b)
        out.append(c if c.isascii() and (c.isalnum() or c in "-._~") else "%%%02X" % b)
    return "".join(out)


def signature(secret, region, method, path, query, headers, payload_sha256, amzdate):
    """The SigV4 signature (hex) of a request to S3: path as sent before encoding, query {name: value}, headers {name:
    value} of every header signed, amzdate as x-amz-date has it (YYYYMMDDTHHMMSSZ)."""
    uri = "/".join(_encode(part) for part in path.split("/"))
    pairs = sorted((_encode(k), _encode(v)) for k, v in query.items())
    query_string = "&".join(k + "=" + v for k, v in pairs)
    names = sorted(h.lower() for h in headers)
    values = {h.lower(): " ".join(str(v).strip().split(" ")) for h, v in headers.items()}
    values = {h: " ".join(w for w in v.split(" ") if w) for h, v in values.items()}
    canonical_headers = "".join(n + ":" + values[n] + "\n" for n in names)
    request = method + "\n" + uri + "\n" + query_string + "\n" + canonical_headers + "\n" + ";".join(names) + "\n" + payload_sha256
    day = amzdate[:8]
    scope = day + "/" + region + "/s3/aws4_request"
    string_to_sign = "AWS4-HMAC-SHA256\n" + amzdate + "\n" + scope + "\n" + hashlib.sha256(request.encode("utf-8")).hexdigest()
    key = ("AWS4" + secret).encode("utf-8")
    for part in (day, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()



# ---------------------------------------------------------------- the fake storage

NS = "http://s3.amazonaws.com/doc/2006-03-01/"
SKEW = 15 * 60


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


def _md5_b64(data):
    return base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode()


class FakeS3:
    """An S3-compatible storage on 127.0.0.1, in a thread. It checks every request as S3 does: the SigV4 signature
    (with signature() above), x-amz-date within 15 minutes of clock(), x-amz-content-sha256 the body's own (never
    UNSIGNED-PAYLOAD), Content-MD5 when sent, and object lock's headers only with Content-MD5 and on a bucket with lock.

        fake = FakeS3(lock=False, page=1000); url = fake.start(); ...; fake.stop()
        fake.objects[bucket][key] = {"data", "at", "lock_until", "mode"}     fake.uploads {upload id: {...}}
        fake.requests: [(method, path, query, status, what)] (no header, so no signature or key, is kept)

    Faults, for the tests: fail(method, what, status, code, times=1) where what is "object", "list", "part",
    "complete", "create", "abort", "lock" or "uploads"; complete_error (each Complete answered 200 with an <Error> of that code, until it's None); truncate_next_get
    (send the declared length but only that many bytes, then close); doctype_next (the next XML body declares a
    DOCTYPE and an ENTITY); huge_next (the next XML body is 2 MiB); drop_token (a listing truncated with no token);
    foreign_key (a listed key outside the prefix asked for); corrupt ({field: text} in the first listed object);
    message (every error's <Message>, so the tests can look for it anywhere); on_put(fake, bucket, key, query), run
    once a PUT's object or part is stored, before it's answered."""

    def __init__(self, access_key_id=ACCESS_KEY_ID, secret=SECRET, region=REGION, bucket=BUCKET, lock=False, page=1000):
        self.access_key_id, self.secret, self.region, self.lock, self.page = access_key_id, secret, region, lock, page
        self.objects, self.uploads, self.requests, self.faults = {bucket: {}}, {}, [], []
        self.host_headers = []   # each request's Host header, as sent
        self.clock = time.time
        self.complete_error = self.truncate_next_get = self.foreign_key = self.on_put = None
        self.doctype_next = self.huge_next = self.drop_token = False
        self.corrupt = {}
        self.message = "zq7 fictional storage words"
        self._ids = 0
        self._lock = threading.Lock()
        self.server = None

    # ---- set-up

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake._handle(self, "GET")

            def do_PUT(self):
                fake._handle(self, "PUT")

            def do_POST(self):
                fake._handle(self, "POST")

            def do_DELETE(self):
                fake._handle(self, "DELETE")

            def do_HEAD(self):
                fake._handle(self, "HEAD")

        class Server(ThreadingHTTPServer):
            def handle_error(self, request, client_address):   # a client that stops sending mid-body, on purpose
                if not isinstance(sys.exc_info()[1], ConnectionError):
                    super().handle_error(request, client_address)

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.host = f"127.0.0.1:{self.port}"
        self.url = f"http://{self.host}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self.url

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def fail(self, method, what, status, code, times=1):
        self.faults.append([method, what, status, code, times])

    def put_object(self, key, data, at=None, bucket=BUCKET, lock_until=None):
        """Put an object straight in, as if it had been sent."""
        self.objects.setdefault(bucket, {})[key] = {"data": bytes(data), "at": self.clock() if at is None else at,
                                                    "lock_until": lock_until, "mode": "COMPLIANCE" if lock_until else None}

    def keys(self, bucket=BUCKET):
        return sorted(self.objects.get(bucket, {}))

    def seen(self, method=None, what=None):
        return [r for r in self.requests if (method is None or r[0] == method) and (what is None or r[4] == what)]

    # ---- answers

    def _xml(self, h, status, body, headers=()):
        body = b'<?xml version="1.0" encoding="UTF-8"?>\n' + body
        if self.doctype_next:
            self.doctype_next = False
            body = (b'<?xml version="1.0"?>\n<!DOCTYPE x [<!ENTITY zq7 "zq7 fictional entity">]>\n'
                    + body.split(b"\n", 1)[1].replace(b"<Code>", b"<Code>&zq7;", 1))
        if self.huge_next:
            self.huge_next = False
            body += b" " * (2 << 20)
        self._send(h, status, body, (("Content-Type", "application/xml"), *headers))

    def _record(self, h, status):
        """The request in self.requests, before it's answered: a test reading them once its answer came finds it."""
        method, path, query, what = h.request_seen
        self.requests.append((method, path, query, status, what))

    def _send(self, h, status, body=b"", headers=()):
        self._record(h, status)
        h.send_response(status)
        for k, v in headers:
            h.send_header(k, v)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(body)

    def _error(self, h, status, code):
        e = lambda s: escape(str(s)).encode()   # noqa: E731
        self._xml(h, status, b"<Error><Code>" + e(code) + b"</Code><Message>" + e(self.message)
                  + b"</Message><RequestId>zq7fictional</RequestId></Error>")
        return status

    # ---- what a request is

    def _where(self, h, path):
        """(bucket, key) of a request: the bucket from Host's first label (virtual-host addressing) when Host is a name
        with a dot, else from the path's first segment."""
        host = (h.headers.get("Host") or "").rsplit(":", 1)[0]
        named = "." in host and not host.replace(".", "").isdigit() and not host.startswith("[")
        if named:
            return host.split(".", 1)[0], path[1:]
        parts = path[1:].split("/", 1)
        return parts[0], parts[1] if len(parts) > 1 else ""

    @staticmethod
    def _what(method, key, query):
        if "object-lock" in query:
            return "lock"
        if "uploads" in query:
            return "create" if method == "POST" else "uploads"
        if "partNumber" in query:
            return "part"
        if "uploadId" in query:
            return "complete" if method == "POST" else "abort"
        if not key and method == "GET":
            return "list"
        return "object"

    def _auth(self, h, method, path, query, body):
        """The status and code of a request S3 would refuse, or None."""
        auth = h.headers.get("Authorization") or ""
        try:
            algorithm, rest = auth.split(" ", 1)
            fields = dict(p.strip().split("=", 1) for p in rest.split(","))
            key_id, day, region, service, term = fields["Credential"].split("/")
            names, sig = fields["SignedHeaders"].split(";"), fields["Signature"]
        except (ValueError, KeyError):
            return 400, "AuthorizationHeaderMalformed"
        if algorithm != "AWS4-HMAC-SHA256" or service != "s3" or term != "aws4_request":
            return 400, "AuthorizationHeaderMalformed"
        if key_id != self.access_key_id:
            return 403, "InvalidAccessKeyId"
        if region != self.region:
            return 400, "AuthorizationHeaderMalformed"
        amzdate = h.headers.get("x-amz-date") or ""
        try:
            at = calendar.timegm(time.strptime(amzdate, "%Y%m%dT%H%M%SZ"))
        except ValueError:
            return 403, "AccessDenied"
        if abs(at - self.clock()) > SKEW:
            return 403, "RequestTimeTooSkewed"
        if amzdate[:8] != day or not {"host", "x-amz-date", "x-amz-content-sha256"} <= set(names):
            return 403, "SignatureDoesNotMatch"
        payload = h.headers.get("x-amz-content-sha256") or ""
        if payload == "UNSIGNED-PAYLOAD":
            return 400, "InvalidRequest"
        signed = {n: h.headers.get(n) for n in names}
        if any(v is None for v in signed.values()):
            return 403, "SignatureDoesNotMatch"
        want = signature(self.secret, region, method, path, query, signed, payload, amzdate)
        if not hmac.compare_digest(want, sig):
            return 403, "SignatureDoesNotMatch"
        if payload != hashlib.sha256(body).hexdigest():
            return 400, "XAmzContentSHA256Mismatch"
        md5 = h.headers.get("Content-MD5")
        if md5 is not None and md5 != _md5_b64(body):
            return 400, "BadDigest"
        locked = h.headers.get("x-amz-object-lock-mode") or h.headers.get("x-amz-object-lock-retain-until-date")
        if locked and (not self.lock or (method == "PUT" and md5 is None)):   # (a multipart upload's: on each part)
            return 400, "InvalidRequest"
        return None

    def _fault(self, method, what):
        with self._lock:
            for f in self.faults:
                if f[0] == method and f[1] == what and f[4] > 0:
                    f[4] -= 1
                    return f[2], f[3]
        return None

    def _handle(self, h, method):
        u = urllib.parse.urlsplit(h.path)
        path = urllib.parse.unquote(u.path)
        query = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
        self.host_headers.append(h.headers.get("Host"))
        n = int(h.headers.get("Content-Length") or 0)
        body = h.rfile.read(n) if n else b""
        bucket, key = self._where(h, path)
        what = self._what(method, key, query)
        h.request_seen = (method, path, query, what)
        refused = self._auth(h, method, path, query, body) or self._fault(method, what)
        if refused:
            self._error(h, *refused)
        elif bucket not in self.objects:
            self._error(h, 404, "NoSuchBucket")
        else:
            getattr(self, "_on_" + what)(h, method, bucket, key, query, body)

    # ---- objects

    def _lock_of(self, h):
        mode, until = h.headers.get("x-amz-object-lock-mode"), h.headers.get("x-amz-object-lock-retain-until-date")
        if not until:
            return None, None
        return mode, calendar.timegm(time.strptime(until, "%Y-%m-%dT%H:%M:%SZ"))

    def _on_object(self, h, method, bucket, key, query, body):
        objects = self.objects[bucket]
        if method == "PUT":
            mode, until = self._lock_of(h)
            objects[key] = {"data": body, "at": self.clock(), "lock_until": until, "mode": mode}
            if self.on_put:   # (before the answer: the client goes on only once it has run)
                self.on_put(self, bucket, key, query)
            self._send(h, 200, b"", (("ETag", f'"{hashlib.md5(body, usedforsecurity=False).hexdigest()}"'),))
            return 200
        if key not in objects:
            return self._error(h, 404, "NoSuchKey")
        if method == "DELETE":
            if (objects[key]["lock_until"] or 0) > self.clock():
                return self._error(h, 403, "AccessDenied")
            del objects[key]
            self._send(h, 204)
            return 204
        data = objects[key]["data"]
        if method == "GET" and self.truncate_next_get is not None:
            cut, self.truncate_next_get = self.truncate_next_get, None
            self._record(h, 200)
            h.send_response(200)
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            h.wfile.write(data[:cut])
            h.wfile.flush()
            h.close_connection = True
            return 200
        self._send(h, 200, data, (("Content-Type", "application/octet-stream"),
                                  ("ETag", f'"{hashlib.md5(data, usedforsecurity=False).hexdigest()}"')))
        return 200

    def _on_list(self, h, method, bucket, key, query, body):
        if query.get("list-type") != "2":
            return self._error(h, 400, "InvalidArgument")
        prefix = query.get("prefix", "")
        names = [k for k in sorted(self.objects[bucket]) if k.startswith(prefix)]
        token = query.get("continuation-token")
        start = int(token.split("-")[1]) if token else 0
        most = min(int(query.get("max-keys", 1000)), self.page)
        page = names[start:start + most]
        more = start + most < len(names)
        e = lambda s: escape(str(s)).encode()   # noqa: E731
        items = []
        for i, k in enumerate(page):
            o = self.objects[bucket][k]
            fields = {"Key": k, "LastModified": _iso(o["at"]), "ETag": '"x"', "Size": len(o["data"]),
                      "StorageClass": "STANDARD"}
            if i == 0 and self.corrupt:
                fields.update(self.corrupt)
                self.corrupt = {}
            items.append(b"<Contents>" + b"".join(b"<%s>%s</%s>" % (f.encode(), e(v), f.encode()) for f, v in fields.items())
                         + b"</Contents>")
        if self.foreign_key:
            items.append(b"<Contents><Key>" + e(self.foreign_key) + b"</Key><LastModified>" + e(_iso(self.clock()))
                         + b"</LastModified><Size>1</Size></Contents>")
            self.foreign_key = None
        tail = b""
        if more and not self.drop_token:
            tail = b"<NextContinuationToken>t-%d</NextContinuationToken>" % (start + most)
        if more:
            self.drop_token = False
        self._xml(h, 200, b'<ListBucketResult xmlns="' + NS.encode() + b'"><Name>' + e(bucket) + b"</Name><Prefix>"
                  + e(prefix) + b"</Prefix><KeyCount>%d</KeyCount><MaxKeys>%d</MaxKeys><IsTruncated>%s</IsTruncated>"
                  % (len(page), most, b"true" if more else b"false") + b"".join(items) + tail + b"</ListBucketResult>")
        return 200

    def _on_lock(self, h, method, bucket, key, query, body):
        if not self.lock:
            return self._error(h, 404, "ObjectLockConfigurationNotFoundError")
        self._xml(h, 200, b'<ObjectLockConfiguration xmlns="' + NS.encode()
                  + b'"><ObjectLockEnabled>Enabled</ObjectLockEnabled></ObjectLockConfiguration>')
        return 200

    # ---- multipart

    def _on_create(self, h, method, bucket, key, query, body):
        with self._lock:
            self._ids += 1
            uid = f"zq7-upload+{self._ids}"
        mode, until = self._lock_of(h)
        self.uploads[uid] = {"bucket": bucket, "key": key, "parts": {}, "initiated": self.clock(), "lock_until": until,
                             "mode": mode}
        e = lambda s: escape(str(s)).encode()   # noqa: E731
        self._xml(h, 200, b'<InitiateMultipartUploadResult xmlns="' + NS.encode() + b'"><Bucket>' + e(bucket)
                  + b"</Bucket><Key>" + e(key) + b"</Key><UploadId>" + e(uid) + b"</UploadId></InitiateMultipartUploadResult>")
        return 200

    def _on_part(self, h, method, bucket, key, query, body):
        u = self.uploads.get(query.get("uploadId"))
        if u is None or u["key"] != key or method != "PUT":
            return self._error(h, 404, "NoSuchUpload")
        if h.headers.get("Content-MD5") is None:
            return self._error(h, 400, "InvalidRequest")
        u["parts"][int(query["partNumber"])] = body
        if self.on_put:
            self.on_put(self, bucket, key, query)
        self._send(h, 200, b"", (("ETag", f'"{hashlib.md5(body, usedforsecurity=False).hexdigest()}"'),))
        return 200

    def _on_complete(self, h, method, bucket, key, query, body):
        u = self.uploads.get(query.get("uploadId"))
        if u is None or u["key"] != key:
            return self._error(h, 404, "NoSuchUpload")
        if self.complete_error:   # (until it's set to None: a client tries an InternalError again)
            self._error(h, 200, self.complete_error)
            return 200
        root = ElementTree.fromstring(body)
        listed = [(int(p.find("PartNumber").text), p.find("ETag").text) for p in root.findall("Part")]
        if [n for n, _ in listed] != sorted(u["parts"]) or any(
                etag != f'"{hashlib.md5(u["parts"][n], usedforsecurity=False).hexdigest()}"' for n, etag in listed):
            return self._error(h, 400, "InvalidPart")
        data = b"".join(u["parts"][n] for n, _ in listed)
        self.objects[bucket][key] = {"data": data, "at": self.clock(), "lock_until": u["lock_until"], "mode": u["mode"]}
        del self.uploads[query["uploadId"]]
        e = lambda s: escape(str(s)).encode()   # noqa: E731
        self._xml(h, 200, b'<CompleteMultipartUploadResult xmlns="' + NS.encode() + b'"><Key>' + e(key)
                  + b"</Key><ETag>\"x-%d\"</ETag></CompleteMultipartUploadResult>" % len(listed))
        return 200

    def _on_abort(self, h, method, bucket, key, query, body):
        if method != "DELETE" or self.uploads.pop(query.get("uploadId"), None) is None:
            return self._error(h, 404, "NoSuchUpload")
        self._send(h, 204)
        return 204

    def _on_uploads(self, h, method, bucket, key, query, body):
        prefix = query.get("prefix", "")
        e = lambda s: escape(str(s)).encode()   # noqa: E731
        items = b"".join(b"<Upload><Key>" + e(u["key"]) + b"</Key><UploadId>" + e(i) + b"</UploadId><Initiated>"
                         + e(_iso(u["initiated"])) + b"</Initiated></Upload>"
                         for i, u in sorted(self.uploads.items()) if u["bucket"] == bucket and u["key"].startswith(prefix))
        self._xml(h, 200, b'<ListMultipartUploadsResult xmlns="' + NS.encode() + b'"><Bucket>' + e(bucket)
                  + b"</Bucket><IsTruncated>false</IsTruncated>" + items + b"</ListMultipartUploadsResult>")
        return 200
