"""Passwords (Argon2id, peppered), session tokens, and sign-in throttling.

Passwords are stored as "pepper1:" + Argon2id of HMAC-SHA256(pepper, password). The pepper is a server secret kept
out of the database's reach (atrest.load_pepper: stored in it only encrypted with the data key), so a copied
sanguity.db can't be checked against guesses without the key file too. Hashes from before the pepper (plain
Argon2id) still verify, and are replaced at the person's next sign-in (needs_rehash).
"""
import array, base64, contextlib, gzip, hashlib, heapq, hmac, ipaddress, math, os, re, secrets, threading, time, unicodedata

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from . import config

_ph = PasswordHasher()   # Argon2id with the library's current recommended parameters (RFC 9106 low-memory profile)
# Each hash takes 64 MiB for a moment. A burst of sign-ins (all passing the throttle before any failure is counted)
# would otherwise run one per worker thread at once and could exhaust a small server's memory, so only a few run
# at once. The rest wait briefly, then give up with Busy (the API answers 503 "try again"): waiting longer would
# hold the worker threads every other request needs.
_slots = threading.BoundedSemaphore(max(1, config.setting("HASH_PARALLEL")))
_DUMMY = _ph.hash(secrets.token_urlsafe(24))   # verified against when the username doesn't exist, so timing doesn't tell


PEPPERED = "pepper1:"
_pepper = None


def set_pepper(value):
    """The 32-byte server secret mixed into password and recovery-code hashes (atrest.load_pepper sets it)."""
    global _pepper
    _pepper = value


def pepper_mac(data):
    """HMAC-SHA256(pepper, data). Refuses to run without the pepper, so nothing is ever stored unpeppered."""
    if _pepper is None:
        raise RuntimeError("The pepper isn't loaded (atrest.load_pepper runs at start-up).")
    return hmac.new(_pepper, data, hashlib.sha256).digest()


def valid_utf8(text):
    """Whether text can be encoded as UTF-8 (False for lone UTF-16 surrogates such as \\ud800 from JSON)."""
    if not isinstance(text, str):
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _peppered(pw):
    return base64.b64encode(pepper_mac(pw.encode("utf-8"))).decode()


class Busy(Exception):
    """Too many password checks are running; try again in a moment."""


@contextlib.contextmanager
def _slot():
    if not _slots.acquire(timeout=config.HASH_WAIT):
        raise Busy()
    try:
        yield
    finally:
        _slots.release()


def hash_password(pw):
    peppered = _peppered(pw)
    with _slot():
        return PEPPERED + _ph.hash(peppered)


def verify_password(stored, pw):
    """True when pw matches. A missing account still costs one hash, so response time doesn't reveal usernames.
    A hash from before the pepper (plain Argon2id) is checked the old way."""
    if not valid_utf8(pw):
        return False
    if stored and stored.startswith(PEPPERED):
        stored, pw = stored[len(PEPPERED):], _peppered(pw)
    with _slot():
        try:
            return _ph.verify(stored or _DUMMY, pw) and stored is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False


def needs_rehash(stored):
    """True for a hash from before the pepper, or one made with weaker Argon2 parameters than today's."""
    if not stored.startswith(PEPPERED):
        return stored.startswith("$argon2")
    try:
        return _ph.check_needs_rehash(stored[len(PEPPERED):])
    except InvalidHashError:
        return False


class _Breached:
    """passwords/common.txt.gz (see its README): about half a million breached passwords, sorted. Kept as one block
    of bytes plus line offsets and searched by bisection, so it costs about 7 MB instead of a set's 40-odd, and is
    loaded only the first time a password is chosen."""
    PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "passwords", "common.txt.gz")

    def __init__(self):
        self._blob, self._starts, self._lock = None, None, threading.Lock()

    def _load(self):
        with self._lock:
            if self._blob is None:
                with gzip.open(self.PATH, "rb") as f:
                    blob = f.read()
                starts = array.array("I", [0])
                i = blob.find(b"\n")
                while i != -1:
                    starts.append(i + 1)
                    i = blob.find(b"\n", i + 1)
                self._blob, self._starts = blob, starts   # the last start is the end of the blob

    def __contains__(self, word):
        if not valid_utf8(word):
            return False
        if self._blob is None:
            self._load()
        key, blob, starts = word.encode("utf-8"), self._blob, self._starts
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            line = blob[starts[mid]:starts[mid + 1] - 1]
            if line < key:
                lo = mid + 1
            elif line > key:
                hi = mid
            else:
                return True
        return False


BREACHED = _Breached()


def _variants(pw):
    """The forms of a password checked against the list: as typed, without spaces, and without digits or
    symbols tacked on at either end ("Correct horse battery staple 1!" is still a famous phrase)."""
    p = pw.strip().lower()
    out = {p, re.sub(r"\s+", "", p)}
    out |= {re.sub(r"^[\W\d_]+|[\W\d_]+$", "", v) for v in list(out)}
    return {v for v in out if len(v) >= 8}


def password_problem(pw, username="", minimum=None):
    """Why a new password is refused, or None. Per NIST SP 800-63B: a minimum length (shorter with two-factor
    sign-in on), no composition rules, and nothing from lists of breached passwords or built from this service's
    name or the username."""
    minimum = minimum or config.setting("PASSWORD_MIN_LENGTH")
    if not isinstance(pw, str) or len(pw) < minimum:
        return f"Use at least {minimum} characters. A few unrelated words make a strong, memorable password."
    if not valid_utf8(pw):
        return "That password contains characters that can't be saved."
    if len(pw) > config.PASSWORD_MAX:
        return f"Use at most {config.PASSWORD_MAX} characters."
    if len(set(pw)) < 4:
        return "That password is too repetitive."
    letters, name = re.sub(r"[^a-z]", "", pw.lower()), re.sub(r"[^a-z]", "", (username or "").lower())
    context = "|".join(re.escape(w) for w in ("sanguity", name) if w)
    if not letters or re.fullmatch(f"(?:{context})+", letters):
        return "Don't build the password from the username or the word Sanguity."
    if any(v in BREACHED for v in _variants(pw)):
        return ("That password appears in lists of breached passwords that attackers try first. "
                "Pick something less common: a few unrelated words work well.")
    return None


def username_typed(name):
    """A new account's name as it's kept: trimmed, without control and format characters (Unicode Cc and Cf: direction
    controls, zero-width spaces and joiners). Look-alike letters and other blank characters stay. The name as it was
    typed still finds the account (accounts.named)."""
    return "".join(c for c in name if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf")).strip()


def username_problem(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
        return "Usernames are 1 to 64 characters."
    if not valid_utf8(name):
        return "Usernames can't contain invalid characters."
    if any(c.isspace() or c in ":/\\<>\"'" for c in name.strip()):
        return "Usernames can't contain spaces or : / \\ < > \" '."
    return None


def new_token():
    return secrets.token_urlsafe(32)


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def same(a, b):
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


class Throttle:
    """Failed sign-ins, in memory (a restart clears them). Keys are "kind:value"; each kind gets its own free tries:

      pair:<step>|<user>|<address>  5    one person guessing at one account
      ip:<step>|<address>          20    one address guessing at many accounts (a household shares one, so more slack)
      user:<step>|<user>           30    many addresses guessing at one account; high enough that a stranger can't
                                         cheaply lock someone out, while still slowing a distributed guesser

    (each built by key(), below: its step's own name first, its parts escaped)

    After a key's free failures inside WINDOW seconds, each further try waits longer (doubling, capped at
    MAX_WAIT). A password is counted before it's checked (take, then give_back for a right one, #1213), so tries sent
    together don't all pass before the first is counted. A user: key also has a hard stop (HOURLY): no more than 100
    failures in any hour, the first included, lifted as the oldest ages out of its hour (ASVS 4.0.3 2.2.1; the
    owner's call, 2026-12-06). So one account guessed at from ever-changing addresses gets at most 100 wrong passwords
    checked in any hour (2,400 a day) at sign-in, and as many again by sessions signed in to it (its own user: key,
    #931, so a stranger at sign-in never holds up the fresh check). It still never locks an account: a browser that
    has signed in to it before is counted on its own key (login_keys), so while the stop holds against everyone else
    its person still gets in. With no such browser they wait until the guessing has stopped for an hour (no admin
    needed): a stranger who keeps up about 100 wrong passwords an hour at the account keeps every new browser out for
    as long as they keep it up, and a restart of the app clears the counts. NIST SP 800-63B's 100 consecutive
    failures isn't met for that reason (a stranger could otherwise lock its owner out); long passwords and a second
    factor carry the rest, and an authenticator's codes do stop after 100 (#928). At most MAX_KEYS keys are kept, so
    a flood of made-up usernames can't exhaust memory. An admin may lower sign-in's free tries, never raise them or
    the hourly stop (SignInThrottle, #1001).
    """
    FREE = {"pair": 5, "ip": 20, "user": 30}
    HOURLY = {"user": 100}   # a hard stop: no more failures than this in any hour, whatever the waits allow
    WINDOW, MAX_WAIT, MAX_KEYS, MAX_TIMES, HOUR = 15 * 60, 15 * 60, 10000, 128, 60 * 60

    def __init__(self):
        self._fails, self._lock = {}, threading.Lock()

    def free(self, kind):
        """The free failures of a key of this kind."""
        return self.FREE.get(kind, 5)

    def _kept(self, kind):
        """How long a key of this kind keeps its failures: its hour, where it has an hourly stop."""
        return self.HOUR if kind in self.HOURLY else self.WINDOW

    def _key_wait(self, key, now):
        kind = key.split(":", 1)[0]
        times = [t for t in self._fails.get(key, ()) if now - t < self._kept(kind)]
        if times:
            self._fails[key] = times
        else:
            self._fails.pop(key, None)
        wait, cap = 0, self.HOURLY.get(kind)
        if cap and len(times) >= cap:   # until the oldest of the last hour's ages out of it
            wait = math.ceil(times[-cap] + self.HOUR - now)
        recent = [t for t in times if now - t < self.WINDOW]
        free = self.free(kind)
        if len(recent) >= free:
            wait = max(wait, int(recent[-1] + min(self.MAX_WAIT, 2 ** min(len(recent) - free, 10) * 30) - now))
        return max(0, wait)

    def wait(self, *keys):
        """Seconds the caller must wait before another try (0 = may try now)."""
        now = time.time()
        with self._lock:
            return max(self._key_wait(k, now) for k in keys)

    def take(self, *keys):
        """A try about to be checked, counted first, under the lock (#1213: tries sent together each passed wait()
        before any was counted, so many more than the free ones were checked): the seconds to wait, with nothing
        counted; or 0, with the try counted as a failure until give_back() takes it back for a right answer."""
        now = time.time()
        with self._lock:
            w = max(self._key_wait(k, now) for k in keys)
            if not w:
                self._add(keys, now)
            return w

    def give_back(self, *keys):
        """A try counted by take() that was right (or never checked): its count taken back."""
        with self._lock:
            for k in keys:
                if (times := self._fails.get(k)):
                    times.pop()
                    if not times:
                        del self._fails[k]

    def fail(self, *keys):
        now = time.time()
        with self._lock:
            self._add(keys, now)

    def _add(self, keys, now):   # (the lock held)
        for k in keys:
            times = self._fails.setdefault(k, [])
            times.append(now)
            del times[:-self.MAX_TIMES]
        if len(self._fails) > self.MAX_KEYS:
            for k in [k for k, t in self._fails.items() if now - t[-1] >= self._kept(k.split(":", 1)[0])]:
                del self._fails[k]
            if len(self._fails) > self.MAX_KEYS:
                # still full: forget a tenth in one go (so this runs once per that many new keys), keys that
                # aren't holding anyone back first, then those with the fewest failures, idlest first; a flood
                # can't wipe a guesser's count early, nor one kept just under its free tries (its hourly stop
                # with it): a flood's one-off keys have one failure each, so they go first
                drop = len(self._fails) - self.MAX_KEYS * 9 // 10
                blocking = lambda k: len(self._fails[k]) >= self.free(k.split(":", 1)[0])
                for k in heapq.nsmallest(drop, self._fails,
                                         key=lambda k: (blocking(k), len(self._fails[k]), self._fails[k][-1])):
                    del self._fails[k]

    def clear(self, *keys):
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


def key(kind, step, *parts):
    """A throttle key: "<kind>:<step>|<part>|<part>…". Every key is built here (#1187): each step (sign-in, its code,
    a signed-in session's password, setup, passkeys, the sign-in provider) has its own fixed name, and each part
    has its "%" and "|" escaped, so no typed text (a username) can spell another step's key, or another part's."""
    return kind + ":" + "|".join([step] + [str(p).replace("%", "%25").replace("|", "%7C") for p in parts])


def password_keys(username, address):
    """Throttle keys for the password asked of a signed-in session (the fresh check, a password change, turning
    two-factor sign-in on or off, adding or removing a passkey): this account at this address, and this account from
    any address (#931: the per-account limit sign-in has, so a session left signed in can't guess from many)."""
    u = username.strip().lower()
    return (key("pair", "pw", u, address), key("user", "pw", u))


def code_keys(uid, address, per_account=True):
    """Throttle keys for a code from the authenticator app or a recovery code (sign-in's second step, the fresh
    check; turning it on and new recovery codes with this address's alone): account uid at this address, and from any."""
    return (key("pair", "2fa", uid, address),) + ((key("user", "2fa", uid),) if per_account else ())


def login_keys(username, address, device=None):
    """Throttle keys for a sign-in. A browser that has signed in to this account before (device = its cookie's
    hash) is counted on its own: other people's failures, from the same address behind a reverse proxy or
    aimed at this account from anywhere, never hold it up, and its own wrong guesses still get the 5 free tries.
    Its key names the account too (#1187): a browser known to two accounts (a shared tablet, or a cookie copied
    from one to the other) counts each apart, so one's right password never clears the count of guesses at the other."""
    u = username.strip().lower()
    if device:
        return (key("pair", "dev", device, u),)
    return (key("pair", "in", u, address), key("ip", "in", address), key("user", "in", u))


def oidc_keys(address, device=None):
    """Throttle keys for a return from the sign-in provider (#1187). A browser that has signed in here before (device
    = its cookie's hash, for any account: the provider says which only after) counts on its own, as at sign-in, so
    others' failures behind the same address never hold it up; any other browser counts with its address."""
    return (key("pair", "oidc", device),) if device else (key("ip", "oidc", address),)


def address_group(ip):
    """Where sign-ins are counted from: an IPv4 address, or an IPv6 address's /64 (one household's, or one attacker's);
    one that carries an IPv4 address (mapped, 6to4's 2002::/16, Teredo's 2001::/32: #1111) by that address, as every
    /64 of it is the same host's."""
    try:
        a = ipaddress.ip_address(str(ip or "").split("%")[0])
    except ValueError:
        return str(ip or "?")[:64]
    if a.version == 6:
        v4 = a.ipv4_mapped or a.sixtofour or (a.teredo[1] if a.teredo else None)
        return str(v4) if v4 else str(ipaddress.ip_network(f"{a}/64", strict=False))
    return str(a)


def passkey_keys(address, device=None, uid=None, step="passkey"):
    """Throttle keys for a passkey's answer (#1187's review), as oidc_keys: a browser that has signed in here before
    (device) counts on its own, any other with its address; the fresh check (uid, the signed-in account) on that
    account at this address, so no one else's failures behind the same address hold up a signed-in session's.
    step="passkey-options" (#1569) uses kind "ip" (never stricter for a known browser or a ticketed second step than
    for an unknown one) and groups addresses by address_group (an IPv6 address's /64)."""
    if step == "passkey-options":
        group = address_group(address)
        if uid is not None:
            return (key("ip", step, "u", uid, group),)
        if device:
            return (key("ip", step, "d", device),)
        return (key("ip", step, group),)
    if uid is not None:
        return (key("pair", step, uid, address),)
    return (key("pair", step, device),) if device else (key("ip", step, address),)


class SignInThrottle(Throttle):
    """Sign-in's, and a signed-in session's password checks (#1001): an admin may lower each kind's free failures in
    Settings → Install → Accounts and sign-in → Sign-in rules (settings.py's security.tries*), read at each failure, never above FREE."""
    limit = None   # settings.py sets it: kind -> the free failures in force for it, or None

    def free(self, kind):
        top = super().free(kind)
        return min(top, (self.limit(kind) if self.limit else None) or top)


throttle = SignInThrottle()
