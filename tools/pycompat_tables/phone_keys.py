"""phone_keys: the keys' part and the last bytes of a phone's backup, as server/phone_backup.py writes and takes them,
with made-up keys and passwords and each salt and nonce counted up. A line's first column says what it is:

  seal    the file's key, the records' keys, a time, the password (JSON, or null), the keys' part _keys_part makes
  open    a keys' part, the password typed (JSON, or null); ok with the file's key, the records' keys, the time and the
          password's form (JSON, or null), or !needs, !wrong, !damaged
  padded  the length of a keys' part without a password whose body is filled out with spaces, ok or !damaged
  tail    the last bytes of a file; v2 and the length it says the keys' part has, !damaged for one above the most a
          keys' part has, test, newer or notours

Bytes are hex, several keys are joined by commas."""
import base64, io, json, os, random, sys, tempfile, unicodedata

CRATE = "vault"
UNICODE = "15.0.0"   # NFC and strip() of a password

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FILE = bytes(range(64, 96))                # made-up keys
DK = bytes(range(32))
DK2 = bytes(range(32, 64))
PASSWORD = "zq7 made-up pa\u00df words"
ACCENTED = "Cr\u00e8me br\u00fbl\u00e9e \u00e0 gogo"   # in NFC


class Counted:
    """In place of crypto's and phone_backup's secrets: each token_bytes is the next number"""

    def __init__(self):
        self.n = 0

    def token_bytes(self, size):
        self.n += 1
        return self.n.to_bytes(size, "big")


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto, offsite, phone_backup
    before = crypto.secrets, phone_backup.secrets
    crypto.secrets = phone_backup.secrets = Counted()
    try:
        with tempfile.TemporaryDirectory() as folder:
            return seals(phone_backup) + opens(crypto, phone_backup) + files(offsite, phone_backup, folder) + tails(phone_backup)
    finally:
        crypto.secrets, phone_backup.secrets = before


def said(value):
    return json.dumps(value).replace(" ", "\\u0020")


def hexes(keys):
    return ",".join(k.hex() for k in keys)


def seals(phone_backup):
    rng = random.Random(4)
    out = []
    for file_key, keys, at, text in ((FILE, [DK], 1765497600, None), (FILE, [DK2, DK], 0, None),
                                     (rng.randbytes(32), [rng.randbytes(32) for _ in range(64)], (1 << 64) - 1, None),
                                     (FILE, [FILE], 1, None), (FILE, [DK], 1765497600, PASSWORD),
                                     (FILE, [DK, DK2], 5, ACCENTED)):
        part = phone_backup._keys_part(file_key, keys, at, text)
        out.append(f"seal\t{file_key.hex()}\t{hexes(keys)}\t{at}\t{said(text)}\t{part.hex()}")
    return out


def opened(phone_backup, part, typed):
    try:
        held, form = phone_backup._open_part(part, typed)
    except phone_backup.CannotRestore as e:
        return {phone_backup.NEEDS_SAID: "!needs", phone_backup.WRONG_SAID: "!wrong",
                phone_backup.DAMAGED_SAID: "!damaged"}[e.said]
    return f"ok {held['file'].hex()} {hexes(held['keys'])} {held['updated']} {said(form)}"


def b64(key):
    return base64.b64encode(key).decode("ascii")


def body(**over):
    d = {"format": 1, "file": b64(FILE), "keys": [b64(DK)], "updated": 1, **over}
    return json.dumps(d, separators=(",", ":")).encode()


def bodies():
    one = b64(DK)
    many = [b64(bytes([i]) * 32) for i in range(65)]
    yield body()
    yield body(keys=[one, b64(DK2)], updated=1765497600)
    for n in (64, 65, 0):
        yield body(keys=many[:n])
    yield body(keys=[one, one])
    yield body(keys=[b64(FILE)])
    for fmt in (True, 0, 2, 1.0, "1", None):
        yield body(format=fmt)
    for key in (None, 1, "", one.rstrip("="), one + "=", one[:-2] + "9=", one[:-2] + "\n=", b64(bytes(31)),
                b64(bytes(33)), "\u00e9" * 44, base64.urlsafe_b64encode(b"\xff" * 32).decode()):
        yield body(file=key)
        yield body(keys=[key])
    for keys in (one, {}, None):
        yield body(keys=keys)
    for updated in (0, (1 << 64) - 1, 1 << 64, 10 ** 30, -1, True, 1.5, "1", None):
        yield body(updated=updated)
    text = body().decode()
    for updated in ("-0", "1e2", "NaN", "Infinity", "9" * 4301):
        yield text.replace('"updated":1', f'"updated":{updated}').encode()
    for field in ("format", "file", "keys", "updated"):
        d = json.loads(body())
        del d[field]
        yield json.dumps(d).encode()
    yield body(writer="u")
    yield body(extra=1)
    yield text.replace('"updated":1', '"updated":1,"updated":1').encode()
    yield text.replace('"format":1', '"format":1,"\\u0066ormat":1').encode()
    yield b" " + body() + b"\n"
    yield b"\xef\xbb\xbf" + body()
    yield body() + b"x"
    yield from (b"", b"{}", b"[]", b"null", b"\xff", b"[" * 3000, b"[" + body() + b"]")


def locked(crypto, phone_backup, text, sealed_body, salt=bytes(range(16))):
    """A keys' part under the password text, whatever its form or length, with a body of our own"""
    return phone_backup.LOCKED + salt + crypto.seal(sealed_body, key=phone_backup._password_key(text, salt))


def opens(crypto, phone_backup):
    cases = [(phone_backup.OPEN + b, None) for b in bodies()]
    cases += [(phone_backup.OPEN + body(), typed) for typed in ("", "anything", "  ")]
    cases += [(b"", None), (phone_backup.OPEN, None), (b"\2" + body(), None), (b"\xff" + body(), PASSWORD),
              (body(), None)]
    plain = phone_backup._keys_part(FILE, [DK, DK2], 7, PASSWORD)
    accented = phone_backup._keys_part(FILE, [DK], 8, ACCENTED)
    nfd = unicodedata.normalize("NFD", ACCENTED)
    cases += [(plain, t) for t in (None, "", " \u3000\u001c ", PASSWORD, "  " + PASSWORD + "\n",
                                   "\u001f\u00a0" + PASSWORD + "\u2029", PASSWORD + "\u200b", PASSWORD.upper(),
                                   PASSWORD.replace("\u00df", "ss"), "short", "x" * 11, "x" * 12, "x" * 256,
                                   "x" * 257)]
    cases += [(accented, t) for t in (nfd, " " + nfd + " ", unicodedata.normalize("NFKD", ACCENTED), ACCENTED)]
    # the lengths that are never derived: 11 and 257 characters, though the part opens with them
    for text in ("x" * 11, "x" * 12, "\U0001f600" * 256, "x" * 257):
        cases.append((locked(crypto, phone_backup, text, body()), text))
    cases.append((locked(crypto, phone_backup, PASSWORD, b"{}"), PASSWORD))
    cases.append((locked(crypto, phone_backup, PASSWORD, body(updated=-1)), PASSWORD))
    # cut short, changed, not sealed
    cases += [(plain[:n], PASSWORD) for n in (1, 16, 17, 20, 17 + 35, 17 + 36, len(plain) - 1)]
    cases += [(plain[:n], None) for n in (17 + 35, 17 + 36)]
    cases += [(plain[:i] + bytes([plain[i] ^ 1]) + plain[i + 1:], PASSWORD)
              for i in (1, 17, 21, 25, len(plain) - 1)]
    cases.append((plain + b"\0", PASSWORD))
    return [f"open\t{part.hex()}\t{said(typed)}\t{opened(phone_backup, part, typed)}" for part, typed in cases]


def files(offsite, phone_backup, folder):
    """Keys' parts of the longest length and past it, which only the whole file's reading refuses"""
    src, sealed = os.path.join(folder, "sanguity-backup-20261211-030000.tar.gz"), os.path.join(folder, "sealed")
    with open(src, "wb") as f:
        f.write(b"made up")
    offsite.seal_file(src, sealed, FILE)
    with open(sealed, "rb") as f:
        archive = f.read()
    out = []
    for length in (phone_backup.KEYS_MOST - 1, phone_backup.KEYS_MOST, phone_backup.KEYS_MOST + 1):
        part = phone_backup.OPEN + body() + b" " * (length - 1 - len(body()))
        file = io.BytesIO(archive + part + len(part).to_bytes(4, "big") + phone_backup.MAGIC)
        try:
            phone_backup._open_file(file, None)
            result = "ok"
        except phone_backup.CannotRestore as e:
            assert e.said == phone_backup.DAMAGED_SAID
            result = "!damaged"
        out.append(f"padded\t{length}\t{result}")
    return out


def tails(phone_backup):
    magic = phone_backup.MAGIC
    ends = [n.to_bytes(4, "big") + magic for n in (0, 1, 100, 8192, 8193, 0xFFFFFFFF, 0x01020304)]
    ends += [(5).to_bytes(4, "big") + magic[:-1] + bytes([v]) for v in range(256)]
    ends += [magic, b"abc" + magic, b"x" * 20 + (7).to_bytes(4, "big") + magic, magic[:-1], magic + b"\0",
             magic.lower(), b"SGPHONF1", b"SGPHONF3", b"SGPHON1", b"1", b"2", b"", b"SGPHONE", b"made up, not ours",
             b"SGPHONE1", b"SGPHONE3", b"SGPHONE9", b"SGPHONE0"]
    out = []
    for end in ends:
        try:
            phone_backup._open_file(io.BytesIO(end), None)
            raise AssertionError("opened")
        except phone_backup.CannotRestore as e:
            if e.said == phone_backup.NEWER_SAID:
                result = "newer"
            elif e.said == phone_backup.TEST_SAID:
                result = "test"
            elif end[-len(magic):] == magic:   # the length it says, as _open_file reads it
                length = int.from_bytes(end[-phone_backup.TAIL:][:4], "big")
                result = f"v2 {length}" if length <= phone_backup.KEYS_MOST else "!damaged"
            else:
                assert e.said in (phone_backup.NOT_OURS_SAID, phone_backup.DAMAGED_SAID)
                result = "notours"
        out.append(f"tail\t{end.hex()}\t{result}")
    return out
