"""Two-factor sign-in: time-based one-time codes (TOTP, RFC 6238, as authenticator apps make them) and one-time
recovery codes. Standard library only. The page draws the QR code from the otpauth address (www/js/qr.js, our own
encoder, #495), as it draws every other QR code.

TOTP here: SHA-1, 6 digits, 30-second steps, accepting the step before and after for clock drift, and never the
same step twice for an account (so a code seen over someone's shoulder can't be replayed).
Wrong codes are counted per account since its last right one (#928, users.totp_fails, accounts.code_try): at
STOP_AFTER (NIST SP 800-63B's limit of consecutive failures) the account's codes stop working, a right one too, until
a recovery code is used or an admin resets two-factor sign-in; the sign-in throttle (security.Throttle) alone forgets
after 15 minutes, which let someone who knows the password try about 2,200 codes a day.
Recovery codes: 10 per account, 8 characters each (about 40 bits), each usable once. Each is stored as
"h1:" + a random 128-bit salt + HMAC-SHA256(pepper, salt + code) (ASVS 2.6.2: a unique salt per code when it has
under 112 bits; the pepper, see security.py, means a copied database alone can't be searched for them). Codes made
before that are plain SHA-256 and keep working until the account's codes are replaced.
"""
import base64, hashlib, hmac, re, secrets, struct, time, unicodedata, urllib.parse

from . import security as sec

ISSUER, DIGITS, PERIOD, DRIFT = "Sanguity", 6, 30, 1
STOP_AFTER = 100   # wrong codes in a row, since the last right one, before the account's codes stop (#928)
RECOVERY_COUNT = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o, 1/i/l to misread


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret, step):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** DIGITS).zfill(DIGITS)


def _digits(text):
    """Six decimal digits as ASCII (full-width or Arabic-Indic digits too), ignoring spaces; None if not (#1562)."""
    out = []
    for ch in text or "":
        if ch.isspace():
            continue
        d = unicodedata.decimal(ch, None)
        if d is None or len(out) == DIGITS:
            return None
        out.append(str(d))
    return "".join(out) if len(out) == DIGITS else None


def looks_like_code(text):
    return _digits(text) is not None


def verify(secret, code, last_step=0, now=None):
    """The time step the code belongs to, or None. Steps at or before last_step are refused (already used)."""
    code = _digits(code)
    if not secret or code is None:
        return None
    current = int((now or time.time()) // PERIOD)
    for step in range(current - DRIFT, current + DRIFT + 1):
        if step > last_step and hmac.compare_digest(_code(secret, step), code):
            return step
    return None


def uri(secret, username):
    label = urllib.parse.quote(f"{ISSUER}:{username}", safe=":")
    return f"otpauth://totp/{label}?" + urllib.parse.urlencode(
        {"secret": secret, "issuer": ISSUER, "algorithm": "SHA1", "digits": DIGITS, "period": PERIOD})


def new_recovery_codes():
    """Plain codes to show once, as xxxx-xxxx."""
    codes = ["".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(8)) for _ in range(RECOVERY_COUNT)]
    return [f"{c[:4]}-{c[4:]}" for c in codes]


def _plain(code):
    return re.sub(r"[\s-]", "", (code or "").lower()).encode("utf-8", "surrogatepass")


def recovery_hash(code):
    """How a new recovery code is stored: salted and peppered."""
    salt = secrets.token_bytes(16)
    return "h1:" + salt.hex() + ":" + sec.pepper_mac(salt + _plain(code)).hex()


def recovery_matches(stored, code):
    """Whether code is the one stored (as recovery_hash makes it, or plain SHA-256 from before the pepper)."""
    if stored.startswith("h1:"):
        _, salt, mac = stored.split(":", 2)
        expected = sec.pepper_mac(bytes.fromhex(salt) + _plain(code)).hex()
    else:
        mac, expected = stored, hashlib.sha256(_plain(code)).hexdigest()
    return hmac.compare_digest(mac, expected)
