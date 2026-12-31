"""sealed_small: what server/crypto.py writes and opens, small values only, with made-up keys and each nonce counted
up, so that the table is the same each time. A line's first column says what it is:

  key      current or older, the key
  sge      which of them, the plaintext, seal() of it
  field    which of them, the plaintext, enc() of it
  dec      a text, what dec() makes of it
  stale    a text, field_needs_resealing() of it: 1, 0, or ! where Python raises
  keyfile  a key file's bytes, the keys Keyring reads from it, joined by commas

Bytes are hex; text is a JSON string (a key file's: its bytes as U+0000 to U+00FF); a refusal is !."""
import base64, hashlib, json, os, random, sys, tempfile

CRATE = "vault"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CURRENT = bytes(range(32))                                # made-up keys
OLDER = hashlib.sha256(b"made-up key 1").digest()
UNKNOWN = hashlib.sha256(b"made-up key 2").digest()
KEYS = {"current": CURRENT, "older": OLDER}


class Counted:
    """In place of crypto's secrets: each token_bytes is the next number"""

    def __init__(self):
        self.n = 0

    def token_bytes(self, size):
        self.n += 1
        return self.n.to_bytes(size, "big")


def key_files():
    """Key files, as a person or an editor may leave one"""
    k = base64.b64encode(CURRENT)
    other = base64.b64encode(OLDER)
    head = b"# Sanguity's encryption key.\n"
    yield from (head + k + b"\n", head + k + b"\n" + other + b"\n", head + other + b"\n" + k + b"\n",
                k, k + b"\n\n\n", b"\n \n\t\n" + k + b"\n", head + k + b"\r\n" + other + b"\r\n",
                head.replace(b"\n", b"\r") + k + b"\r" + other + b"\r", k + b"\n\r" + other,
                k + b"\n" + k + b"\n", k + b"=\n", k + b"==\n", k.rstrip(b"=") + b"\n", k[:-2] + b"\n",
                k + b"text\n", k + b" text\n", k + b" # mine\n", b"  " + k + b"  \n", b"\t" + k + b"\x0c\n",
                k[:10] + b" " + k[10:] + b"\n", b'"' + k + b'"\n', b"key=" + k + b"\n", b"KEY: " + k + b"\n",
                k + b"\x0c" + other + b"\n", k + b" " + other + b"\n", k.rstrip(b"=") + other + b"\n",
                k + b"\x0b\n\x1c\n\x1d\x1e\x1f\n", k + b"\x00\n", k + b"\n\x00\n", k + b"\x7f\n", k + b"\n\x7f\n",
                b" #" + k + b"\n", k + b"\n #x\n", k + b"\n# " + other + b"\n", k + b"\n#\n", k + b"\n=\n",
                k + b"\n!\n", k + b"\n  =  \n", k + b"\nnot a key\n", b"short\n" + k + b"\n",
                base64.b64encode(bytes(31)) + b"\n", base64.b64encode(bytes(33)) + b"\n",
                base64.b64encode(bytes(64)) + b"\n", b"", b"\n", head, b"====\n",
                b"\xef\xbb\xbf" + k + b"\n", k + b"\n# cl\xc3\xa9\n", k + b"\n# \xe9\n", k + b"\x85\n",
                k + b"\xc2\xa0\n", k.decode().encode("utf-16"), k + b"\n" * 2 + other + b"\n# end")
    rng = random.Random("key files")
    pieces = [k, other, k[:-1], b"=", b"==", b"#", b" ", b"\t", b"\n", b"\n", b"\n", b"\r", b"\r\n", b"\x0c",
              b"\x1c", b"x", b"abcd", b'"']
    for _ in range(400):
        yield b"".join(rng.choice(pieces) for _ in range(rng.randrange(1, 8)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto
    before = crypto.secrets, crypto.keyring
    crypto.secrets, crypto.keyring = Counted(), crypto.Keyring(os.devnull)
    try:
        return rows(crypto)
    finally:
        crypto.secrets, crypto.keyring = before
        crypto._ciphers.clear()


def rows(crypto):
    rng = random.Random("sealed_small")
    out = [f"key\t{name}\t{key.hex()}" for name, key in KEYS.items()]
    fields = {}
    for name, key in KEYS.items():
        crypto.keyring.hand_over([key])   # to write with it
        for size in (0, 1, 16, 5000):
            data = rng.randbytes(size)
            out.append(f"sge\t{name}\t{data.hex()}\t{crypto.seal(data).hex()}")
            text = "".join(rng.choice("abc XYZ 019\n\"\\\x00é\u2028\U0001F600") for _ in range(size))
            fields[name, size] = crypto.enc(text)
            out.append(f"field\t{name}\t{json.dumps(text)}\t{json.dumps(fields[name, size])}")

    def sealed_field(plain, key):
        return crypto.FIELD + base64.b64encode(crypto._seal(plain, key)).decode()

    good, old = fields["current", 16], fields["older", 1]
    body = good[len(crypto.FIELD):]
    # a text whose base64 ends in "=", one in "==" and one in neither
    shapes = [sealed_field(b"made-up"[:n], CURRENT) for n in (1, 2, 3)]
    texts = [good, old, "", "plain", "enc:2:x", "ENC:1:x", "enc:1", " " + good, "x" + good, "enc:1:", "enc:1:=",
             "enc:1:x", "enc:1:AAAA", "enc:1:!!!!", "enc:1:é", good + "é", good + " ", good + "\n", good + "=",
             good + "==", good + "QUJD", good + "!", "enc:1:" + " ".join(body), "enc:1:\n" + body,
             "enc:1:=" + body, "enc:1:" + body[:10] + "=" + body[10:], "enc:1:" + body[:11] + "=" + body[11:],
             good[:-1], good[:-4], good[:40], sealed_field(b"made-up", UNKNOWN),
             sealed_field(b"\xff\xfe", CURRENT), sealed_field(b"\xed\xa0\x80", CURRENT),   # not UTF-8
             sealed_field(b"\xc0\xaf", OLDER)]
    for field in shapes:
        texts += [field, field.rstrip("="), field + "=", field + "QUJD", field + "é"]
    # the same bytes under another magic, and a whole SGE1 value where the field wants it without
    texts.append("enc:1:" + base64.b64encode(crypto.MAGIC + base64.b64decode(body)).decode())
    for _ in range(100):   # a character changed
        at = rng.randrange(len(crypto.FIELD), len(good))
        texts.append(good[:at] + rng.choice("ABCz09+/=! ") + good[at + 1:])
    crypto.keyring.hand_over([CURRENT, OLDER])
    for text in dict.fromkeys(texts):
        try:
            said = json.dumps(crypto.dec(text))
        except (crypto.KeyError_, ValueError):
            said = "!"
        try:
            stale = str(int(crypto.field_needs_resealing(text)))
        except ValueError:
            stale = "!"
        out.append(f"dec\t{json.dumps(text)}\t{said}")
        out.append(f"stale\t{json.dumps(text)}\t{stale}")

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "made_up_keys")
        for data in dict.fromkeys(key_files()):
            with open(path, "wb") as f:
                f.write(data)
            try:
                read = ",".join(k.hex() for k in crypto.Keyring(path)._read())
            except crypto.KeyError_:
                read = "!"
            out.append(f"keyfile\t{json.dumps(data.decode('latin-1'))}\t{read}")
    return out
