"""passwords: what server/security.py and server/twofactor.py make of stored password hashes, tokens and recovery
codes, with a made-up pepper and each salt fixed, so that the table is the same each time. A line's first column says
what it is:

  pepper    the pepper
  mac       data, pepper_mac() of it
  check     a stored hash, a typed password, verify_password() of the two, needs_rehash() of the stored one
  beyond    the same, for a hash Python takes and the Rust refuses: nothing Sanguity ever wrote
  above     the same, for costs above today's that are still within what needs_rehash reads
  token     a token, token_hash() of it
  made      a salt, a code, recovery_hash() of the code with that salt
  recovery  a stored code hash, a typed code, recovery_matches() of the two: 1, 0, or ! where Python raises

Bytes are hex; text is a JSON string; a yes is 1, a no 0, and a check that raises is 0, as no one signs in by it."""
import base64, hashlib, json, os, sys

CRATE = "vault"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PEPPER = bytes(range(32))                      # made up
SMALL = dict(m=64, t=1, p=1)                   # costs that make a check quick
CURRENT = dict(m=65536, t=3, p=4)


def salt(n, size=16):
    return (hashlib.sha512(b"made-up salt %d" % n).digest() * 2)[:size]


class Counted:
    """In place of twofactor's secrets: each token_bytes is the next salt"""

    def __init__(self):
        self.n = 0

    def token_bytes(self, size):
        self.n += 1
        return salt(1000 + self.n, size)


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import security, twofactor
    before = security._pepper, twofactor.secrets
    security.set_pepper(PEPPER)
    twofactor.secrets = Counted()
    try:
        return rows(security, twofactor)
    finally:
        security.set_pepper(before[0])
        twofactor.secrets = before[1]


def rows(security, twofactor):
    from argon2 import low_level

    def argon(secret, n, m, t, p, length=32, salt_size=16, kind="ID", version=19):
        return low_level.hash_secret(secret.encode("utf-8"), salt(n, salt_size), time_cost=t, memory_cost=m,
                                     parallelism=p, hash_len=length, type=getattr(low_level.Type, kind),
                                     version=version).decode("ascii")

    def peppered(password, n, **how):
        return security.PEPPERED + argon(security._peppered(password), n, **how)

    out = [f"pepper\t{PEPPER.hex()}"]
    for data in (b"", b"abc", bytes(range(200))):
        out.append(f"mac\t{data.hex()}\t{security.pepper_mac(data).hex()}")

    def check(stored, typed, kind="check"):
        try:
            ok = security.verify_password(stored, typed)
        except ValueError:   # a stored text that isn't ASCII
            ok = False
        try:
            stale = security.needs_rehash(stored)
        except ValueError:
            stale = False
        out.append(f"{kind}\t{json.dumps(stored)}\t{json.dumps(typed)}\t{int(ok)}\t{int(stale)}")

    # the twelve hashes: as written today, from before the pepper, with other costs, and odd passwords
    today = peppered("correct horse battery staple", 1, **CURRENT)
    composed = peppered("caf\u00e9 au lait \U0001F600", 2, **SMALL)
    old = argon("made-up older password", 3, **CURRENT)
    empty = peppered("", 4, **SMALL)
    long = peppered("x" * 999 + "y", 5, **SMALL)
    earlier = argon("made-up older password", 6, m=19456, t=2, p=1)
    earlier_peppered = peppered("made-up password", 7, m=19456, t=2, p=1)
    short_hash = argon("made-up password", 8, m=102400, t=2, p=8, length=16)   # argon2-cffi's costs before 21.2
    short_salt = peppered("made-up password", 9, salt_size=8, **SMALL)
    most_passes = peppered("made-up password", 10, m=64, t=10, p=1)
    most_lanes = peppered("made-up password", 11, m=131, t=1, p=16)   # m isn't a multiple of 4p
    most_memory = argon("made-up password", 12, m=262144, t=1, p=1)

    check(today, "correct horse battery staple")
    check(today, "correct horse battery stapler")
    check(composed, "caf\u00e9 au lait \U0001F600")
    check(composed, "cafe\u0301 au lait \U0001F600")   # the accent apart: another password
    check(old, "made-up older password")
    check(empty, "")
    check(empty, " ")
    check(long, "x" * 999 + "y")
    check(long, "x" * 1000)
    check(earlier, "made-up older password")
    check(earlier, "made-up other password")
    for stored in (earlier_peppered, short_salt):
        check(stored, "made-up password")
    # Python takes these; no version of Sanguity hashed with such costs (argon2-cffi 25.1.0 in every one)
    above = [short_hash, most_passes, most_lanes, most_memory]
    # one cost above today's and the others below
    above += [peppered("made-up password", n, **how) for n, how in (
        (30, dict(m=65537, t=1, p=1)), (31, dict(m=64, t=4, p=1)), (32, dict(m=64, t=1, p=5)))]
    for stored in above:
        check(stored, "made-up password", "above")
    # a NUL is a character of a password like any other
    for stored in (peppered("made-up\0password", 15, **SMALL), argon("made-up\0password", 16, **SMALL)):
        check(stored, "made-up\0password")
    # the pepper's own hash isn't a password, and a peppered hash isn't checked without it
    check(today[len(security.PEPPERED):], "correct horse battery staple")
    check(security.PEPPERED + argon("made-up password", 13, **SMALL), "made-up password")

    # texts Python refuses, each a change to one it takes
    good = peppered("made-up password", 14, **SMALL)
    check(good, "made-up password")
    head, kind, version, costs, its_salt, its_hash = good.split("$")

    def text(*, head=head, kind=kind, version=version, costs=costs, its_salt=its_salt, its_hash=its_hash):
        return "$".join(x for x in (head, kind, version, costs, its_salt, its_hash) if x is not None)

    def other_bits(b64):
        """The same bytes, with a bit of the last character that no byte takes"""
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        return b64[:-1] + alphabet[alphabet.index(b64[-1]) + 1]

    altered = [text(costs=c) for c in (
        "m=64,t=1,p=01", "m=064,t=1,p=1", "m=64,t=+1,p=1", "m=64,t= 1,p=1", "t=1,m=64,p=1", "m=64,p=1,t=1",
        "m=64,t=1", "m=64,t=1,p=1,keyid=", "m=64,t=1,p=1,data=AAAA", "m=64,t=1,p=1,", "m=65,t=1,p=1",
        "m=64,t=0,p=1", "m=64,t=1,p=0", "m=7,t=1,p=1", "m=,t=1,p=1", "m=64 ,t=1,p=1", "M=64,t=1,p=1",
        "m=4294967296,t=1,p=1", "m=18446744073709551680,t=1,p=1", "m=64,t=1,p=1.0", "m=0x40,t=1,p=1")]
    altered += [text(version=v) for v in (None, "v=18", "v=16", "v=019", "v=20", "v=", "V=19")]
    altered += [text(kind=k) for k in ("argon2i", "argon2d", "ARGON2ID", "argon2", "argon2id ", "")]
    altered += [text(head=h) for h in ("pepper2:", "PEPPER1:", "pepper1: ", "pepper1:pepper1:", " pepper1:", "")]
    altered += [text(its_salt=s) for s in (its_salt + "==", its_salt[:-1], other_bits(its_salt), "", "AAAA",
                                           its_salt.replace(its_salt[3], "-"), its_salt + " ")]
    altered += [text(its_hash=h) for h in (its_hash + "=", its_hash[:-1], its_hash[:-2], its_hash[:-4],
                                           other_bits(its_hash), "", "AAAA", its_hash + "AAAA", "_" + its_hash[1:],
                                           its_hash[:5] + "\u00e9" + its_hash[6:])]
    altered += [good + s for s in ("\n", "\r\n", " ", "$", "$x", "x")] + [" " + good, "\n" + good]
    altered += [good[:n] for n in range(0, len(good), 7)]
    altered += ["pepper1:", "plain", "$argon2id$", "pepper1:$argon2id$", "$argon2id$v=19$m=64,t=1,p=1$$",
                "made-up password"]
    for stored in altered:
        check(stored, "made-up password")

    # what Python takes and the Rust doesn't: nothing Sanguity ever wrote
    def beyond(secret="made-up password", n=20, m=64, t=1, p=1, **how):
        return peppered(secret, n, m=m, t=t, p=p, **how)

    for stored in (beyond(kind="I", m=64, t=3), beyond(kind="D"), beyond(version=16),
                   beyond(version=16).replace("$v=16", ""), beyond(length=12), beyond(length=65), beyond(salt_size=65),
                   beyond(t=11), beyond(m=136, p=17), beyond(m=262145), good + "\x00", good + "\x00more"):
        check(stored, "made-up password", "beyond")

    for token in ("", "abc", "a" * 43, "AbC-_9" * 7, "t\u00f6ken \U0001F511", "x" * 1000):
        out.append(f"token\t{json.dumps(token)}\t{security.token_hash(token)}")

    codes = ["abcd-efgh", "mnpq-rstk", "uvwx-yz23", "4567-89ab"]
    stored = {}
    for code in codes + ["", "ABCD EFGH"]:
        stored[code] = twofactor.recovery_hash(code)
        out.append(f"made\t{stored[code].split(':')[1]}\t{json.dumps(code)}\t{json.dumps(stored[code])}")

    def recovery(hashed, typed):
        try:
            said = str(int(twofactor.recovery_matches(hashed, typed)))
        except (ValueError, TypeError):
            said = "!"
        out.append(f"recovery\t{json.dumps(hashed)}\t{json.dumps(typed)}\t{said}")

    def legacy(code):
        return hashlib.sha256(code.encode()).hexdigest()

    for code in codes:
        plain = code.replace("-", "")
        for hashed in (stored[code], legacy(plain)):
            for typed in (code, plain, code.upper(), " " + code + " \n", "-".join(plain), "--" + plain,
                          "\t".join(plain), plain[:4] + "\u00a0" + plain[4:], plain[:4] + "\u3000" + plain[4:],
                          "\x1c".join(plain), plain[:4] + "\u200b" + plain[4:], plain[:4] + "\u2013" + plain[4:],
                          plain[:4] + "_" + plain[4:], plain[:-1], plain + "a", plain[::-1], "",
                          plain.replace("k", "\u212a"), "\uff41" + plain[1:], "\u0130" + plain[1:]):
                recovery(hashed, typed)
    mine = stored["abcd-efgh"]
    _, its_salt, mac = mine.split(":")
    empty_salt = "h1::" + security.pepper_mac(b"abcdefgh").hex()
    for hashed in (mine, f"h1:{its_salt.upper()}:{mac}", f"h1:{its_salt}:{mac.upper()}", f"H1:{its_salt}:{mac}",
                   f"h1: {its_salt[:2]}\t{its_salt[2:]}\n:{mac}", f"h1:{its_salt[:1]} {its_salt[1:]}:{mac}",
                   f"h1:{its_salt[:-1]}:{mac}", f"h1:{its_salt}g0:{mac}", f"h1:{its_salt}:{mac[:-2]}",
                   f"h1:{its_salt}:{mac}:x", f"h1:{its_salt}:{mac} ", f"h1:{its_salt}:", f"h1:{its_salt}",
                   f"h1:{mac}", "h1:", empty_salt, "", mac, legacy("abcdefgh"), legacy("abcdefgh").upper(),
                   legacy("abcdefgh") + "\n", "h2:" + its_salt + ":" + mac):
        recovery(hashed, "abcd-efgh")
    return out
