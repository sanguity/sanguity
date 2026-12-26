"""The one way out to the network (#97, #59). Every request Sanguity's server makes to another host goes through
here, and nothing in server/ opens a socket, resolves a name or imports an HTTP client any other way
(tests/test_outside.py checks the imports).

A request needs a Permit: what it is for, the hosts it may contact, and how a contact is recorded. Permits are made
in outside.py from what the install has been told to contact (a connected source's hosts, as an admin set it up and
tested it; the host of a Health Link someone confirmed), so a host nobody connected is refused here, whatever the
calling code asks for. A permit's hosts are read again before each request: disconnecting a source, or an admin
removing it, stops the next request even in the middle of a pull.

  Permit(purpose, hosts, record=None)     hosts: a set of "host[:port]", or a function giving the current set
  permit.also(host)                       a host the confirmed request itself names; only for one-off fetches, never
                                          for sources (a Health Link's other hosts are confirmed first, #919)
  resolve(permit, url) -> [ip]            the host's addresses (getaddrinfo), for a caller that checks them (shl.py)
  connection(permit, url, purpose=None, ip=None, timeout=..., context=None, deadline=None) -> http.client connection,
                                          not yet connected; with ip, it connects to that address (checked beforehand)
                                          while the certificate is still checked for the host (https), or the
                                          Host header still names it (http: #1130, so a name checked once isn't
                                          looked up again to another address); with deadline (https, #1550), no read
                                          waits past that time.monotonic()
  Errors                                  what a host that didn't answer, or broke off, raises: (OSError, HTTPException)
  why(e) -> str                           one of those in plain words, for people ("its name wasn't found")
  local_address(ip) -> bool               (#1554) private, loopback, link-local or CARRIER_GRADE (100.64.0.0/10,
                                          Tailscale's): what the outbound proxy skips, and where settings lets a
                                          notification server use http://

  open_socket(name, port, ip=None, timeout)   (#1159) a socket to name, through the outbound proxy (PROXY, set by
                                          outside.py from Outside connections') unless the host is local or on its bypass
                                          list: HTTP CONNECT or SOCKS5, with its username and password if it has them;
                                          a name only the proxy looks up, an address checked beforehand as it is
  proxy_answers()                         whether the proxy in force takes a connection (its settings are kept on it)

In demo mode (#1176, `config.DEMO`) every one of these refuses with `DEMO_SAID` before any lookup, record or connection;
`proxy_answers` answers True without asking. In phone mode (`config.PHONE`, phone.py) the same, with `PHONE_SAID`.

Each host is recorded once per permit and purpose (record(host, purpose)), before anything is sent to it, so an
attempt that fails is listed too. Only the host is recorded: never a path, query, token or anything else sent.
"""
import base64, http.client, ipaddress, re, socket, ssl, time, urllib.parse

from . import config

Errors = (OSError, http.client.HTTPException)
DEFAULT_PORTS = {"https": 443, "http": 80}


def why(e):
    """what went wrong reaching a host, in plain words (#528: a failed test said "didn't answer (gaierror)", the name
    of a Python exception)"""
    if isinstance(e, socket.gaierror):
        return "its name wasn't found (check the address)"
    if isinstance(e, TimeoutError):
        return "it took too long to answer"
    if isinstance(e, ConnectionRefusedError):
        return "it refused the connection"
    if isinstance(e, ssl.SSLCertVerificationError):
        return "its HTTPS certificate isn't valid"
    if isinstance(e, ssl.SSLError):
        return "the secure connection failed"
    if isinstance(e, ProxyError):   # (#1159) its own words
        return str(e)
    return "the connection broke off"


class Refused(Exception):
    """Sanguity won't contact this host for this purpose."""


DEMO_SAID = "Demo mode makes no outside contact."   # (#1176) demo mode: nothing leaves the server, whatever a permit or a switch says
PHONE_SAID = "The phone app makes no outside contact."   # phone mode: as demo mode


def norm(host):
    """host[:port] lowercased, without a port of 443 or 80: how hosts are compared and listed."""
    host = str(host or "").strip().lower()
    for p in (":443", ":80"):
        if host.endswith(p):
            return host[:-len(p)]
    return host


def _name(hostname):
    """(#1188) A host name as it's compared with the permits and the blocks, looked up, sent (SNI, Host), told to the
    proxy and logged: lowercased, without a trailing dot. One form for all of them, so a name can't be one host to the
    comparisons and another to the lookup."""
    return (hostname or "").lower().rstrip(".")


def host_of(url):
    """The host a URL names, as listed: lowercased, with the port unless it's the scheme's default."""
    u = urllib.parse.urlsplit(url)
    try:
        port = u.port
    except ValueError:
        port = None
    name = _name(u.hostname)
    if ":" in name:
        name = f"[{name}]"
    return name if port in (None, DEFAULT_PORTS.get(u.scheme.lower())) else f"{name}:{port}"


class Permit:
    def __init__(self, purpose, hosts, record=None):
        self.purpose = purpose
        self._hosts = hosts
        self._record = record
        self._also = set()
        self._seen = set()

    def hosts(self):
        hs = self._hosts() if callable(self._hosts) else self._hosts
        return {norm(h) for h in hs or ()} | self._also

    def allows(self, host):
        return norm(host) in self.hosts()

    def also(self, host):
        self._also.add(norm(host))

    def contact(self, host, purpose=None):
        """Check host and record the contact (once per purpose). Raises Refused."""
        host = norm(host)
        policy(self, host)
        if host not in self.hosts():
            raise Refused(f"Sanguity won't contact {host}: it isn't one of the hosts allowed for "
                          f"{(purpose or self.purpose).lower()}.")
        key = (host, purpose or self.purpose)
        if key not in self._seen:
            self._seen.add(key)
            if self._record:
                self._record(host, purpose or self.purpose)


NOTHING = Permit("nothing", set())   # allows no host
POLICY = None   # (#1167) outside.py sets it: (purpose, host) -> why it's refused, or None
ADDRESS_POLICY = None   # (#1167's review) outside.py sets it: (ip) -> why that address is refused, or None


def policy(permit, host):
    """(#1167) Outside connections' switches and blocks, before anything else, whatever the permit says: the master
    switch, a blocked host, the permit's kind switched off. Read at each request (outside.refusal)."""
    if config.DEMO:
        raise Refused(DEMO_SAID)
    if config.PHONE:
        raise Refused(PHONE_SAID)
    if POLICY is None:   # (outside.py not imported yet: it sets it as it is)
        from . import outside   # noqa: F401
    why = POLICY(permit.purpose, host)
    if why:
        raise Refused(why)


def address_policy(ips):
    """(#1167's review) The addresses a name resolved to (or one checked beforehand): refused when one is blocked."""
    if ADDRESS_POLICY is None:
        from . import outside   # noqa: F401
    for ip in ips:
        why = ADDRESS_POLICY(ip)
        if why:
            raise Refused(why)


def _split(url):
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except (ValueError, TypeError, AttributeError):
        raise Refused("That isn't an address Sanguity can contact.") from None
    scheme = u.scheme.lower()
    if scheme not in DEFAULT_PORTS or not _name(u.hostname):
        raise Refused("That isn't an address Sanguity can contact.")
    if not _name(u.hostname).isascii():
        # (#1188) Python would look up, connect to and send its IDNA form (a fullwidth letter or dot, a soft hyphen:
        # another spelling of a blocked or proxied host), while the permits and the blocks compare it as written.
        # An internationalised name is taken in its ASCII ("xn--") form, which is compared as it is looked up.
        raise Refused(f"Sanguity won't contact {host_of(url)}: a host name with letters outside plain ASCII isn't taken. "
                      "Write an internationalised name in its xn-- form.")
    if _other_spelling(_name(u.hostname)):
        # (#1188's review) 1572395790, 0x5db8d70e, 013556153416, 93.0xb8.215.14: the lookup takes each as an IPv4
        # address, while the permits, the blocks and the proxy's bypass would compare it as a name. An address has one
        # spelling here: dotted decimal.
        raise Refused(f"Sanguity won't contact {host_of(url)}: write an IPv4 address as four decimal numbers, "
                      "like 93.184.215.14.")
    return scheme, _name(u.hostname), port or DEFAULT_PORTS[scheme]


def _other_spelling(name):
    """(#1188's review) Whether a name the resolver reads as an IPv4 address isn't one as written (all digits, hex,
    octal, fewer than four parts)."""
    try:
        ipaddress.ip_address(name)
        return False
    except ValueError:
        pass
    try:
        socket.inet_aton(name)
        return True
    except (OSError, ValueError):
        return False


def resolve(permit, url):
    """The addresses of url's host, once the permit allows the host (no contact is recorded: nothing is sent to it)."""
    _, name, port = _split(url)
    policy(permit, host_of(url))
    if not permit.allows(host_of(url)):
        raise Refused(f"Sanguity won't contact {host_of(url)}: it isn't one of the hosts allowed for "
                      f"{permit.purpose.lower()}.")
    infos = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)
    ips = list(dict.fromkeys(i[4][0] for i in infos))
    address_policy(ips)
    return ips


# ---------------------------------------------------------------- (#1159) the outbound proxy

class ProxyError(OSError):
    """The outbound proxy didn't take the connection: said in plain words (never its password)."""


class Proxy:
    """An HTTP (CONNECT) or SOCKS5 proxy every outside connection goes through, but the local ones and the bypass
    list's. The permit, the contact's record and an address checked beforehand apply as without one: the proxy is
    asked for that address then (and the certificate still checked for the host); else for the name, which only the
    proxy looks up."""
    def __init__(self, scheme, host, port, user="", password="", bypass=()):
        self.scheme, self.host, self.port, self.user, self.password = scheme, host, int(port), user or "", password or ""
        self.bypass = [b for b in bypass if b]

    def bypasses(self, name, ip=None):
        name = (name or "").lower().strip("[]").rstrip(".")
        for addr in (name, ip):
            try:
                a = ipaddress.ip_address(str(addr).split("%")[0]) if addr else None
            except ValueError:
                a = None
            if a is not None:
                if local_address(a):
                    return True
                for b in self.bypass:
                    try:
                        if a in ipaddress.ip_network(b, strict=False):
                            return True
                    except ValueError:
                        continue
                if addr == name:
                    # (#1188's review) an address written as the host is answered from the address alone: a public
                    # one (an IPv6 literal has no dot) goes through the proxy, never on to the local names' rules
                    return False
        if name == "localhost" or "." not in name or name.endswith(LOCAL_SUFFIXES):
            return True
        return any(name == b or (b.startswith(".") and (name.endswith(b) or name == b[1:])) for b in self.bypass)


def local_address(ip):
    """An address of the local network: private, loopback, link-local or the carrier-grade range (Tailscale's). The
    one rule for what the outbound proxy skips and where http:// may send notifications (server_settings.local_host,
    #1554) or a sharing address may point (#1339)."""
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in CARRIER_GRADE)


CARRIER_GRADE = ipaddress.ip_network("100.64.0.0/10")
LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home", ".internal", ".localdomain", ".home.arpa")
PROXY = None   # outside.py sets it: () -> the Proxy in force, or None; read before each connection


def proxy_for(name, ip=None):
    p = PROXY() if PROXY else None
    return None if p is None or p.bypasses(name, ip) else p


def _read_until(sock, end, most=16384):
    data = b""
    while end not in data:
        chunk = sock.recv(1024)
        if not chunk:
            raise ProxyError("the outbound proxy broke off")
        data += chunk
        if len(data) > most:
            raise ProxyError("the outbound proxy's answer was too long")
    return data


def _exactly(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ProxyError("the outbound proxy broke off")
        data += chunk
    return data


def _http_connect(sock, p, host, port):
    target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    head = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
    if p.user:
        head += "Proxy-Authorization: Basic " + base64.b64encode(f"{p.user}:{p.password}".encode()).decode() + "\r\n"
    sock.sendall((head + "\r\n").encode())
    status = _read_until(sock, b"\r\n\r\n").split(b"\r\n", 1)[0].split()
    code = status[1] if len(status) > 1 else b""
    if code == b"407":
        raise ProxyError("the outbound proxy wants a username and password it wasn't given")
    if code != b"200":
        raise ProxyError(f"the outbound proxy refused it ({code.decode(errors='replace')[:3] or 'no answer'})")


def _socks5(sock, p, host, port):
    sock.sendall(b"\x05\x02\x00\x02" if p.user else b"\x05\x01\x00")
    ver, method = _exactly(sock, 2)
    if ver != 5 or method == 0xFF:
        raise ProxyError("the outbound proxy (SOCKS5) took none of the ways to sign in Sanguity offers")
    if method == 2:
        if not p.user:
            raise ProxyError("the outbound proxy wants a username and password it wasn't given")
        u, w = p.user.encode()[:255], p.password.encode()[:255]
        sock.sendall(bytes([1, len(u)]) + u + bytes([len(w)]) + w)
        if _exactly(sock, 2)[1] != 0:
            raise ProxyError("the outbound proxy refused its username and password")
    try:
        a = ipaddress.ip_address(host)
        addr = (b"\x01" if a.version == 4 else b"\x04") + a.packed
    except ValueError:
        name = host.encode("idna")[:255]
        addr = b"\x03" + bytes([len(name)]) + name   # the proxy looks the name up, never this server
    sock.sendall(b"\x05\x01\x00" + addr + port.to_bytes(2, "big"))
    _, rep, _, kind = _exactly(sock, 4)
    _exactly(sock, {1: 4, 4: 16}.get(kind) or _exactly(sock, 1)[0])
    _exactly(sock, 2)
    if rep != 0:
        raise ProxyError({2: "the outbound proxy's rules don't allow it", 3: "the outbound proxy can't reach that network",
                          4: "the outbound proxy can't reach that host", 5: "the host refused the outbound proxy",
                          6: "it took too long to answer the outbound proxy"}.get(rep, "the outbound proxy refused it"))


def open_socket(name, port, ip=None, timeout=20):
    """A connected socket to name (at ip, checked beforehand, when given), through the outbound proxy unless it's
    bypassed. Only connection() and probe() use it, once their permit allowed the host."""
    if config.DEMO:
        raise Refused(DEMO_SAID)
    if config.PHONE:
        raise Refused(PHONE_SAID)
    p = proxy_for(name, ip)
    if ip:
        address_policy([ip])
    if p is None:
        if ip:
            return socket.create_connection((ip, port), timeout)
        # (#1167's review) looked up here, each address checked against the blocks, and connected to as checked
        ips = list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)))
        address_policy(ips)
        err = None
        for a in ips:
            try:
                return socket.create_connection((a, port), timeout)
            except OSError as e:
                err = e
        raise err or OSError(f"{name} has no address")
    sock = socket.create_connection((p.host, p.port), timeout)
    try:
        (_socks5 if p.scheme == "socks5" else _http_connect)(sock, p, ip or name, port)
    except BaseException:
        sock.close()
        raise
    return sock


def proxy_answers(timeout=5):
    """(#1159) Whether the outbound proxy in force takes a connection (nothing is sent to it): tried and kept on that."""
    if config.DEMO or config.PHONE:
        return True   # (#1176) never used in demo or phone mode, so never asked
    p = PROXY() if PROXY else None
    if p is None:
        return True
    try:
        socket.create_connection((p.host, p.port), timeout).close()
        return True
    except OSError:
        return False


class _Until(ssl.SSLSocket):
    """(#1550) An HTTPS socket whose each read waits its timeout at most, and never past a deadline (time.monotonic()):
    a server sending a byte now and then, in its headers or its body, can't hold the request past it. Without a
    deadline (a context shared with another connection meanwhile), a read as any socket's. tick, when set, is called
    about once a second while a read waits, up to the deadline alone, and what it raises ends the read."""
    deadline = wait = tick = None

    def recv_into(self, buffer, nbytes=None, flags=0):
        if self.deadline is None:
            return super().recv_into(buffer, nbytes, flags)
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("past the request's deadline")
        while self.tick is not None:
            self.tick()
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("past the request's deadline")
            self.settimeout(min(1, left))
            try:
                return super().recv_into(buffer, nbytes, flags)
            except TimeoutError:
                continue
        self.settimeout(min(self.wait, left))
        return super().recv_into(buffer, nbytes, flags)


class _Response(http.client.HTTPResponse):
    """Every outside answer is read through this: the size of a chunk must be hex digits and nothing
    else (no sign, prefix or separator), so a body can't go on past the size a caller allows."""
    def _read_next_chunk_size(self):
        line = self.fp.readline(http.client._MAXLINE + 1)
        if len(line) > http.client._MAXLINE:
            raise http.client.LineTooLong("chunk size")
        size = line.split(b";", 1)[0].strip()
        if not re.fullmatch(rb"[0-9A-Fa-f]{1,16}", size):
            raise ValueError("chunk size")   # (read as an incomplete answer, http.client's own)
        return int(size, 16)


class _Conn(http.client.HTTPSConnection):
    """HTTPS to host (at an address checked beforehand, when given), through the outbound proxy unless bypassed; the
    certificate is checked for host."""
    response_class = _Response

    def __init__(self, host, port, ip, timeout, context, deadline=None):
        super().__init__(host, port, timeout=timeout, context=context)
        self._ip, self._deadline = ip, deadline

    def connect(self):
        sock = open_socket(self.host, self.port, self._ip, self.timeout)
        if self._deadline is None:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
            return
        was = self._context.sslsocket_class   # (the caller's context: given back as it was)
        self._context.sslsocket_class = _Until
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        finally:
            self._context.sslsocket_class = was
        self.sock.deadline, self.sock.wait = self._deadline, self.timeout


class _ConnHTTP(http.client.HTTPConnection):
    """Plain HTTP to host, as _Conn; the Host header still names host."""
    response_class = _Response

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = open_socket(self.host, self.port, self._ip, self.timeout)


def tls_context():
    """The TLS settings every outside connection uses: certificates checked, TLS 1.2 or later (Python's own default
    since 3.10, said here so a reader sees it)."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def connection(permit, url, purpose=None, ip=None, timeout=20, context=None, deadline=None):
    """A connection to url's host, after the permit allows it and the contact is recorded. Raises Refused. deadline
    (https only, #1550): a time.monotonic() past which no read waits (the context given back as it was)."""
    scheme, name, port = _split(url)
    permit.contact(host_of(url), purpose)
    if ip:   # (#1167's review) an address checked beforehand: not a blocked one
        address_policy([ip])
    if scheme == "https":
        return _Conn(name, port, ip, timeout, context or tls_context(), deadline)
    if deadline is not None:
        raise ValueError("a deadline is for https only")
    return _ConnHTTP(name, port, ip, timeout)


def probe(permit, url, timeout=10):
    """(#1167) Whether url's host is reachable, step by step: [{"step": "name" | "connect" | "tls", "ok", "said"}],
    stopping at the first that fails. The name is looked up here, or by the outbound proxy; nothing is sent beyond the
    TLS handshake (for https). Under the permit, its contact recorded first. Raises Refused."""
    scheme, name, port = _split(url)
    permit.contact(host_of(url))
    steps, p = [], proxy_for(name)

    def step(what, ok, said):
        steps.append({"step": what, "ok": ok, "said": said})
        return ok
    if p:
        step("name", True, f"looked up by the outbound proxy ({p.host}:{p.port})")
    else:
        try:
            ips = list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)))
        except Errors as e:
            step("name", False, why(e))
            return steps
        step("name", True, ", ".join(ips[:4]))
    try:
        sock = open_socket(name, port, None, timeout)
    except Errors as e:
        step("connect", False, why(e))
        return steps
    try:
        step("connect", True, f"port {port}" + (" through the outbound proxy" if p else ""))
        if scheme == "https":
            try:
                tls = tls_context().wrap_socket(sock, server_hostname=name)
                step("tls", True, f"{tls.version()}, its certificate valid for {name}")
                sock = tls
            except Errors as e:
                step("tls", False, why(e))
    finally:
        sock.close()
    return steps
