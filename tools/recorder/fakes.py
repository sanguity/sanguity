"""The others a scene of over_http.py needs to answer: a notification server (ntfy), an S3 and a WebDAV storage, a
sign-in provider and an outbound proxy, each on 127.0.0.1 in a thread of the scene's process; and what each received,
written as it is recorded. The first three are the tests' own (tests/fake*.py). Standard library only.

  World(names, clock)   the fakes of names, started      world.values   what a step's {name} stands for
  world.take()          what they received since the last look, written      world.swaps   [(as it was, as written)]
"""
import base64, hashlib, importlib.util, json, os, random, re, shutil, socket, ssl, sys, tempfile, threading, time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TESTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tests")
# every key, token and password a scene gives the server; made up, and never written: each by its name in < >
SECRETS = {
    "ntfy_token": "tk_madeupnotificationtoken0001",
    "s3_key_id": "ZQ7FICTIONALKEYID000",
    "s3_secret": "zq7FictionalSecretKey/ForTestsOnly000000",
    "webdav_password": "zq7-fictional-app-password-00000",
    "oidc_secret": "madeup-client-secret-lantern-pebble",
    "proxy_password": "madeup-proxy-password-harbour",
    # the phone receiver's, one for each profile of the receiver's scene, and one no profile has
    "receiver_first": "madeup-receiver-secret-first-0001",
    "receiver_cycle": "madeup-receiver-secret-cycle-0007",
    "receiver_iphone": "madeup-receiver-secret-iphone-0009",
    "receiver_wrong": "madeup-receiver-secret-nobodys-0000",
    "s3_wrong": "madeup-s3-secret-nobodys-0000", "webdav_wrong": "madeup-webdav-nobodys-0000",
    "oidc_wrong": "madeup-client-secret-nobodys-0000",
}
HUGE = 3 << 20   # bytes of a "huge" answer: past what 0.4.2 reads of a sign-in provider's or a storage's
LINGER_SECONDS, LINGER_BYTES = 5, 16 << 20   # the most of a client's bytes a fake waits for, and reads, after answering
WEBDAV_USER, PROXY_USER, BUCKET, CLIENT_ID = "alice", "sanguity", "my-sanguity", "sanguity"


def _module(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TESTS, name + ".py"))
    out = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(out)
    return out


def hide(text):
    """text with every secret of SECRETS as its name, as it is or URL-encoded."""
    for name, value in SECRETS.items():
        for spelled in (value, urllib.parse.quote_plus(value), urllib.parse.quote(value, safe="")):
            text = text.replace(spelled, f"<{name}>")
    return text


class Sink:
    """What the fakes received, in the order they answered."""

    def __init__(self):
        self.got, self._lock = [], threading.Lock()

    def add(self, **message):
        with self._lock:
            self.got.append(message)

    def take(self):
        with self._lock:
            out, self.got = self.got, []
        return out


class _Tee:
    def __init__(self, f):
        self.f, self.got = f, []

    def read(self, *a):
        out = self.f.read(*a)
        self.got.append(out)
        return out

    def __getattr__(self, name):
        return getattr(self.f, name)


def _fault(owner, method, path):
    """The fault owner (a server, or the proxy) has for this request, used up by one; else None. A fault is {"kind",
    "method"?, "path"? (a part of it), "times"? (1)}."""
    f = getattr(owner, "fault", None)
    if not f or f.get("method", method) != method or f.get("path", "") not in path or not f.get("times", 1):
        return None
    f["times"] = f.get("times", 1) - 1
    return f["kind"]


def faulty(kind, content_type="application/json"):
    """(the bytes a fault of kind answers, what is recorded of it). "drop": nothing, the connection closed."""
    head = "HTTP/1.1 {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nConnection: close\r\n{}\r\n"
    if kind == "redirect":
        return head.format("302 Found", content_type, 0, "Location: http://127.0.0.1:9/elsewhere\r\n").encode(), 302
    if kind in ("garbage", "huge"):
        body = b"not what was asked <{" if kind == "garbage" else \
            (b"<a>" if "xml" in content_type else b'{"a":"') + b"a" * HUGE
        return head.format("200 OK", content_type, len(body), "").encode() + body, 200
    if kind == "nothttp":
        return b"ZZZ not HTTP\r\n\r\n", "not HTTP"
    if kind == "drop":
        return b"", "dropped"
    raise ValueError(f"no fault called {kind}")


def linger(sock):
    """Close the sending side of a connection that has been answered, then read what the client still sends until it
    closes too, for LINGER_SECONDS and LINGER_BYTES at most. Closing with bytes unread would reset the connection in place
    of ending it, and what the client then sees would hang on which of the two got there first."""
    end, left = time.monotonic() + LINGER_SECONDS, LINGER_BYTES
    try:
        sock.shutdown(socket.SHUT_WR)
        while left > 0 and (wait := end - time.monotonic()) > 0:
            sock.settimeout(wait)
            if not (more := sock.recv(65536)):
                break
            left -= len(more)
    except OSError:   # weakened: a connection already closed or reset has nothing left to be read
        pass


class _Noted:
    """A connection that calls note before it is shut down or closed."""
    def __init__(self, sock, note):
        self.sock, self.note = sock, note

    def shutdown(self, how):
        self.note()
        self.sock.shutdown(how)

    def close(self):
        self.note()
        self.sock.close()

    def __getattr__(self, name):
        return getattr(self.sock, name)


def tap(server, name, sink, content_type="application/json"):
    """server's handler replaced by one that tells sink each request and the status it answered."""
    class Tapped(server.RequestHandlerClass):
        def parse_request(self):
            self.rfile, self.told = getattr(self.rfile, "f", self.rfile), True   # (a request it can't parse: not told)
            ok = super().parse_request()
            self.rfile, self.told = _Tee(self.rfile), not ok   # (no request, or one it refused itself: not one to tell)
            if ok and (kind := _fault(self.server, self.command, self.path)):
                self.told = True
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                answer, said = faulty(kind, content_type)
                sink.add(to=name, method=self.command, path=self.path, headers=list(self.headers.items()),
                         body=b"".join(self.rfile.got), answered=said)
                try:
                    self.wfile.write(answer)
                    self.wfile.flush()
                except OSError:   # weakened: the server stopped reading an answer too big for it, which is the point
                    pass
                self.close_connection = True
                return False
            if ok:
                self.connection = _Noted(self.request, self.note_dropped)
            return ok

        def handle_one_request(self):
            self.told = True   # until a request is read
            super().handle_one_request()
            self.note_dropped()

        def note_dropped(self):
            """Told, before the connection goes: a request that a fault of the fake's own gives no answer."""
            if not getattr(self, "told", True):
                self.told = True
                sink.add(to=name, method=self.command, path=self.path, headers=list(self.headers.items()),
                         body=b"".join(getattr(self.rfile, "got", ())), answered="dropped")

        def send_response(self, code, message=None):
            if not getattr(self, "told", True):
                self.told = True
                sink.add(to=name, method=self.command, path=self.path, headers=list(self.headers.items()),
                         body=b"".join(self.rfile.got), answered=code)
            super().send_response(code, message)

        def finish(self):
            super().finish()
            linger(self.request)
    server.RequestHandlerClass = Tapped


# ---------------------------------------------------------------- the sign-in provider

def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _prime(rng, bits):
    small = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]
    while True:
        n = rng.getrandbits(bits) | (3 << (bits - 2)) | 1
        if any(n % p == 0 for p in small):
            continue
        d, s = n - 1, 0
        while not d & 1:
            d, s = d >> 1, s + 1
        for _ in range(24):
            x = pow(rng.randrange(2, n - 1), d, n)
            if x in (1, n - 1):
                continue
            for _ in range(s - 1):
                x = x * x % n
                if x == n - 1:
                    break
            else:
                break
        else:
            return n


def rsa_key(seed):
    """(n, e, d) of a 2048-bit RSA key made from seed: the same at each run, and no key written anywhere."""
    rng, e = random.Random(seed), 65537
    while True:
        p, q = _prime(rng, 1024), _prime(rng, 1024)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e:
            return p * q, e, pow(e, -1, phi)


def rs256(key, data):
    n, _, d = key
    size = (n.bit_length() + 7) // 8
    info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(data).digest()
    padded = b"\x00\x01" + b"\xff" * (size - len(info) - 3) + b"\x00" + info
    return pow(int.from_bytes(padded, "big"), d, n).to_bytes(size, "big")


class Provider:
    """An OpenID Connect provider, as tests/fakeoidc.py but with the standard library alone: discovery, JWKS, the
    browser's authorization (authorize) and the token endpoint. A scene sets: person, claims (added to the ID token;
    null takes one out), sign ("RS256", "stranger": a key not in the JWKS, "none"), down (every request answers 503),
    auth_method, token_answer ([status, body] from the token endpoint in place of its own), discovery_changes (over
    the discovery document's fields)."""
    PATH = "/realms/home"

    def __init__(self, clock):
        self.clock, self.key, self.stranger = clock, rsa_key("provider"), rsa_key("stranger")
        self.person = {"sub": "kim-subject-1", "preferred_username": "kim (fictional)"}
        self.claims, self.sign, self.down, self.auth_method = {}, "RS256", False, "client_secret_basic"
        self.codes, self.made = {}, 0
        self.token_answer, self.discovery_changes = None, {}

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                path = urllib.parse.urlsplit(self.path).path
                if fake.down:
                    return self._send(503, {"error": "temporarily unavailable"})
                if path == fake.PATH + "/.well-known/openid-configuration":
                    return self._send(200, fake.discovery())
                if path == fake.PATH + "/certs":
                    n, e, _ = fake.key
                    return self._send(200, {"keys": [{"kty": "RSA", "kid": "rsa-1", "use": "sig", "alg": "RS256",
                                                      "n": _b64(n.to_bytes(256, "big")),
                                                      "e": _b64(e.to_bytes(3, "big"))}]})
                self._send(404, {"error": "not found"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
                if fake.down:
                    return self._send(503, {"error": "temporarily unavailable"})
                if urllib.parse.urlsplit(self.path).path == fake.PATH + "/token":
                    if fake.token_answer:
                        return self._send(*fake.token_answer)
                    return self._send(*fake.exchange(form, self.headers.get("Authorization")))
                self._send(404, {"error": "not found"})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        self.issuer = f"http://{self.host}{self.PATH}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def discovery(self):
        return {"issuer": self.issuer, "authorization_endpoint": self.issuer + "/auth",
                "token_endpoint": self.issuer + "/token", "jwks_uri": self.issuer + "/certs",
                "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "token_endpoint_auth_methods_supported": [self.auth_method], **self.discovery_changes}

    def authorize(self, url):
        """What the provider's page does once the person signed in there: (code, state) for the way back."""
        asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.made += 1
        code = f"madeup-code-{self.made}"
        self.codes[code] = (asked, dict(self.person))
        return code, asked.get("state", "")

    def exchange(self, form, auth):
        client, secret = form.get("client_id"), form.get("client_secret")
        if auth and auth.startswith("Basic "):
            client, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
        if urllib.parse.unquote_plus(client or "") != CLIENT_ID or \
                urllib.parse.unquote_plus(secret or "") != SECRETS["oidc_secret"]:
            return 401, {"error": "invalid_client"}
        got = self.codes.pop(form.get("code", ""), None)
        if not got or form.get("redirect_uri") != got[0].get("redirect_uri"):
            return 400, {"error": "invalid_grant"}
        asked, person = got
        if _b64(hashlib.sha256(form.get("code_verifier", "").encode()).digest()) != asked.get("code_challenge"):
            return 400, {"error": "invalid_grant", "error_description": "PKCE verification failed"}
        now = int(self.clock())
        claims = {"iss": self.issuer, "aud": CLIENT_ID, "exp": now + 300, "iat": now, "auth_time": now,
                  "nonce": asked.get("nonce"), **person, **self.claims}
        claims = {k: v for k, v in claims.items() if v is not None}
        header = {"alg": "none" if self.sign == "none" else "RS256", "typ": "JWT", "kid": "rsa-1"}
        signed = (_b64(json.dumps(header).encode()) + "." + _b64(json.dumps(claims).encode()))
        key = self.stranger if self.sign == "stranger" else self.key
        signature = b"" if self.sign == "none" else rs256(key, signed.encode())
        token = signed + "." + _b64(signature)
        return 200, {"access_token": "madeup-access", "token_type": "Bearer", "id_token": token}


# ---------------------------------------------------------------- the outbound proxy

class Proxy:
    """An outbound proxy on one port for HTTP CONNECT and SOCKS5. By itself it goes no further: CONNECT is answered
    `status`, SOCKS5 "not allowed", so nothing is ever contacted. A "pass" fault answers 200 and is the far host
    itself, over TLS with a certificate this process trusts (trust), answering `releases`. socks_sign_in False: the
    SOCKS5 username and password are refused. far: a fault of faulty's that the far host answers in place of releases."""

    def __init__(self, sink):
        self.sink, self.status, self.fault, self.socks_sign_in = sink, 403, None, True
        self.tls, self.far, self.folders = None, None, []
        self.releases = {"tag_name": "v9.9.9", "html_url": "https://github.com/sanguity/sanguity/releases/tag/v9.9.9",
                         "body": "## Upgrade notes\nA made-up release."}
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.host = f"127.0.0.1:{self.sock.getsockname()[1]}"

    def start(self):
        self.sock.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()

    def trust(self, host="api.github.com"):
        """A certificate for host from an authority made here, which this process's TLS is told to trust. Its keys are
        new at each run and nothing of them is recorded."""
        from cryptography import x509   # the server's own requirement, in the image too
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)   # OpenSSL checks it by the machine's own clock
        folder = tempfile.mkdtemp()
        self.folders.append(folder)

        def made(name, key, signer, issuer, extensions):
            builder = x509.CertificateBuilder().subject_name(name).issuer_name(issuer).public_key(key.public_key()) \
                .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1)) \
                .not_valid_after(now + datetime.timedelta(days=2))
            for extension, critical in extensions:
                builder = builder.add_extension(extension, critical)
            return builder.sign(signer, hashes.SHA256())

        def named(text):
            return x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, text)])
        root, leaf = (ec.generate_private_key(ec.SECP256R1()) for _ in range(2))
        authority = named("made-up authority")
        ident = x509.SubjectKeyIdentifier.from_public_key(root.public_key())
        ca = made(authority, root, root, authority, [
            (x509.BasicConstraints(ca=True, path_length=None), True), (ident, False),
            (x509.KeyUsage(True, False, False, False, False, True, True, False, False), True)])
        cert = made(named(host), leaf, root, authority, [
            (x509.SubjectAlternativeName([x509.DNSName(host)]), False),
            (x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ident), False)])
        pem = serialization.Encoding.PEM
        files = {"ca.pem": ca.public_bytes(pem), "leaf.pem": cert.public_bytes(pem) + leaf.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())}
        for name, data in files.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)
        os.environ["SSL_CERT_FILE"] = os.path.join(folder, "ca.pem")
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(os.path.join(folder, "leaf.pem"))

    def stop(self):
        """No more connections, and the folder of the certificate's files gone."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:   # weakened: one never started has nothing to shut down
            pass
        self.sock.close()
        while self.folders:
            shutil.rmtree(self.folders.pop())

    def _serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:   # weakened: stopped
                return
            c.settimeout(10)
            try:
                with c, c.makefile("rb", buffering=0) as f:
                    first = f.read(1)
                    if first == b"\x05":
                        self._socks(c, f)
                    elif first:
                        self._connect(c, f, first)
                    if c.fileno() >= 0:   # (not a tunnel: _far's TLS socket has taken it over, and ends it itself)
                        linger(c)
            except OSError:   # weakened: a client that gives up on an answer leaves the proxy serving the next
                continue

    def _connect(self, c, f, first):
        line = (first + f.readline()).decode("latin-1").rstrip("\r\n")
        headers = []
        while (more := f.readline().decode("latin-1").rstrip("\r\n")):
            headers.append(tuple(more.split(": ", 1)))
        method, target, _ = line.split(" ", 2)
        kind = _fault(self, method, target)
        if kind == "pass":
            self.sink.add(to="proxy", method=method, path=target, headers=headers, body=b"", answered=200)
            c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            return self._far(c, target)
        answer, said = faulty(kind) if kind else (
            f"HTTP/1.1 {self.status} Refused\r\nContent-Length: 0\r\n\r\n".encode(), self.status)
        self.sink.add(to="proxy", method=method, path=target, headers=headers, body=b"", answered=said)
        c.sendall(answer)

    def _far(self, c, target):
        """The host at the end of the tunnel."""
        with self.tls.wrap_socket(c, server_side=True) as s, s.makefile("rb") as f:
            method, path, _ = f.readline().decode("latin-1").split(" ", 2)
            headers = []
            while (more := f.readline().decode("latin-1").rstrip("\r\n")):
                headers.append(tuple(more.split(": ", 1)))
            data = json.dumps(self.releases).encode()
            answer, said = faulty(self.far) if self.far else (
                f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n"
                "Connection: close\r\n\r\n".encode() + data, 200)
            self.sink.add(to="proxy", method=method, path=f"https://{target.removesuffix(':443')}{path}",
                          headers=headers, body=b"", answered=said)
            s.sendall(answer)
            linger(s)

    def _socks(self, c, f):
        def read(n):
            got = b""
            while len(got) < n and (more := f.read(n - len(got))):
                got += more
            return got
        methods = list(read(read(1)[0]))
        use = 2 if 2 in methods else 0
        c.sendall(bytes([5, use]))
        headers = [("methods", ",".join(map(str, methods)))]
        if use == 2:
            read(1)
            user, password = (read(read(1)[0]).decode() for _ in range(2))
            headers += [("user", user), ("password", password)]
            if not self.socks_sign_in:
                self.sink.add(to="proxy", method="SOCKS5", path="sign-in", headers=headers, body=b"", answered=1)
                return c.sendall(b"\x01\x01")
            c.sendall(b"\x01\x00")
        _, _, _, kind = read(4)
        host = socket.inet_ntoa(read(4)) if kind == 1 else read(read(1)[0]).decode()
        port = int.from_bytes(read(2), "big")
        self.sink.add(to="proxy", method="SOCKS5", path=f"{host}:{port}", headers=headers, body=b"", answered=2)
        c.sendall(b"\x05\x02\x00\x01\x00\x00\x00\x00\x00\x00")


# ---------------------------------------------------------------- all of them

def _basic(value):
    """A Basic credential named: who and which secret it is, or that it is neither."""
    try:
        user, _, password = base64.b64decode(value[6:], validate=True).decode().partition(":")
    except (ValueError, UnicodeDecodeError):
        return "Basic <unreadable>"
    known = {v: k for k, v in SECRETS.items()}
    name = known.get(urllib.parse.unquote_plus(password), "other")
    return f"Basic <base64 of {urllib.parse.unquote_plus(user)}:<{name}>>"


def written(message, opened=None, verifiers=None):
    """One received request as it is recorded: secrets by name; what changes with each port, key or file time (a
    signature, a sealed body and what is said of its length and hashes) as its shape, after checking it. opened(bytes):
    what a sealed body holds, said beside its first four bytes. verifiers: {PKCE verifier: its number} so far, each
    numbered by first appearance."""
    body = message["body"]
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    headers = []
    for name, value in message["headers"]:
        low = name.lower()
        if low in ("authorization", "proxy-authorization") and value.startswith("Basic "):
            value = _basic(value)
        value = re.sub(r"Signature=[0-9a-f]{64}", "Signature=<signature>", value)
        if text is None:
            if low == "content-length":
                value = "<length>" if value == str(len(body)) else "<another length>"
            elif low == "content-md5":
                value = "<md5 of the body>" if value == base64.b64encode(hashlib.md5(body).digest()).decode() \
                    else "<another md5>"
            elif low == "x-amz-content-sha256":
                value = "<sha256 of the body>" if value == hashlib.sha256(body).hexdigest() else "<another sha256>"
        headers.append([name, value])
    kind = next((v for n, v in message["headers"] if n.lower() == "content-type"), "")
    if text is None:
        text = {"sealed": body[:4].decode("latin-1"), **(opened(body) if opened else {})}
    elif kind == "application/x-www-form-urlencoded":
        verifiers = {} if verifiers is None else verifiers
        text = {k: f"<code-verifier-{verifiers.setdefault(v, len(verifiers) + 1)}>" if k == "code_verifier" else v
                for k, v in urllib.parse.parse_qsl(text)}
    return {"to": message["to"], "method": message["method"], "path": message["path"], "headers": headers,
            "body": text, "answered": message["answered"]}


class World:
    """The fakes of names ("ntfy", "s3", "webdav", "provider", "proxy"), started."""

    def __init__(self, names, clock):
        self.sink, self.fakes, self.clock = Sink(), {}, clock
        self.values = dict(SECRETS)   # what {name} stands for in a scene's step
        self.swaps = []
        self.opened, self.verifiers = None, {}
        for name in names:
            self._start(name)

    def _start(self, name):
        if name == "ntfy":
            fake = _module("fakentfy").FakeNtfy()
            url, host, server = fake.url, fake.host, fake.server
        elif name == "s3":
            fake = _module("fakes3").FakeS3(SECRETS["s3_key_id"], SECRETS["s3_secret"], bucket=BUCKET)
            fake.clock = self.clock
            url = fake.start()
            host, server = fake.host, fake.server
        elif name == "webdav":
            fake = _module("fakewebdav").FakeWebDAV(WEBDAV_USER, SECRETS["webdav_password"])
            fake.clock = self.clock
            fake.start()
            url, host, server = fake.url, fake.host, fake.server
        elif name == "provider":
            fake = Provider(self.clock)
            fake.start()
            url, host, server = fake.issuer, fake.host, fake.server
        elif name == "proxy":
            fake = Proxy(self.sink)
            fake.start()
            url, host, server = f"http://{fake.host}", fake.host, None
            self.values["socks"] = f"socks5://{fake.host}"
        else:
            raise ValueError(f"no fake called {name}")
        if server is not None:
            tap(server, name, self.sink, "application/xml" if name in ("s3", "webdav") else "application/json")
        self.fakes[name] = fake
        self.values[name] = url
        self.swaps.append((host, f"<{name}-address>"))

    def set(self, name, changes):
        """A scene's change to how a fake behaves: its attributes; "fail": the arguments of the storage's fail();
        "fault": a fault of _fault's, for its next requests."""
        fake = self.fakes[name]
        for key, value in changes.items():
            if key == "fail":
                fake.fail(*value)
            elif key == "fault":
                if value.get("kind") == "pass":
                    fake.trust()
                if name in self.unused():
                    raise ValueError(f"the fake {name} still has a fault nothing used")
                setattr(fake if name == "proxy" else fake.server, "fault", {"times": 1, **value})
            elif not hasattr(fake, key):
                raise ValueError(f"the fake {name} has no {key}")
            else:
                setattr(fake, key, value)

    def stop(self):
        """What the fakes left on the disk removed; their threads end with the scene's process."""
        if "proxy" in self.fakes:
            self.fakes["proxy"].stop()

    def unused(self):
        """The fakes with a fault no request has used up: what a scene meant to happen didn't."""
        left = []
        for name, fake in self.fakes.items():
            owner = fake if name == "proxy" else fake.server
            if (getattr(owner, "fault", None) or {}).get("times", 0):
                left.append(name)
        return left

    def take(self):
        return [written(m, self.opened, self.verifiers) for m in self.sink.take()]
