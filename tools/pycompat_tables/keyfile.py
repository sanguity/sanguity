"""keyfile: what server/crypto.py makes of a key file on disk: which keys it opens it with, what add_key leaves in it
and what make_key_file writes. A line's first column says what it is:

  load  a key file's bytes, the keys Keyring reads from it, joined by commas
  add   a key file's bytes, its bytes after add_key, the keys Keyring then reads from it
  make  the bytes make_key_file writes

Bytes of a file are a JSON string whose characters are its bytes (U+0000 to U+00FF); keys are hex; a refusal is !.
Every key in it is made up; the one add_key and make_key_file are given as new is bytes 64 to 95."""
import base64, hashlib, json, os, random, sys, tempfile

CRATE = "vault"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIRST = bytes(range(32))                                   # made-up keys
SECOND = hashlib.sha256(b"made-up key 1").digest()
NEW = bytes(range(64, 96))


class Given:
    """In place of crypto's secrets: the new key is always the made-up NEW"""

    def token_bytes(self, size):
        assert size == len(NEW)
        return NEW


def edited():
    """Key files as a person or an editor may leave one"""
    k, o = base64.b64encode(FIRST), base64.b64encode(SECOND)
    head = b"# Sanguity's encryption key.\n# One key per line.\n"
    yield from (head + k + b"\n", head + k + b"\n" + o + b"\n", head + o + b"\n" + k + b"\n", k + b"\r\n", b"# x\n" + k + b"\n",
                k, k + b"\n\n\n", b"\n \n\t\n" + k + b"\n", k + b"\n# below\n" + o + b"\n# end",
                head + k + b"\r\n" + o + b"\r\n", head.replace(b"\n", b"\r") + k + b"\r" + o + b"\r",
                k + b"\n\r" + o, k + b"\n" + k + b"\n",
                k + b"=\n", k + b"==\n", k + b"text\n", k + b" text\n", k + b" # mine\n", b"  " + k + b"  \n",
                k[:10] + b" " + k[10:] + b"\n", k[:10] + b"\t" + k[10:] + b"\r\n", b'"' + k + b'"\n',
                b"key=" + k + b"\n", k + b" " + o + b"\n", k + b"\x0c" + o + b"\n", k + b"\x0b# later\n",
                k + b"\x0c\n", b"# old:\x0c" + o + b"\n" + k + b"\n", b"# a\x0cnote\n" + k + b"\n",
                b"# a\x1c\n" + k + b"\n", k[:20] + b"\x0c" + k[20:] + b"\n", k + b"\x1d====\n",
                b" #" + k + b"\n", k + b"\n #x\n", k + b"\n  =  \n", k + b"\nnot a key\n", b"short\n" + k + b"\n",
                k.rstrip(b"=") + b"\n", k[:-2] + b"\n", base64.b64encode(bytes(31)) + b"\n",
                base64.b64encode(bytes(33)) + b"\n", b"", b"\n", head, b"====\n", b"# x\x0c" + k + b"\n",
                b"\xef\xbb\xbf" + k + b"\n", k + b"\n# cl\xc3\xa9\n", k + b"\n# \xe9\n", k + b"\x85\n",
                k + b"\xc2\xa0\n", k.decode().encode("utf-16"), head + (k + b"\n") * 70)


def every_byte():
    """Each ASCII byte, and some above, in every place it can stand in a two-key file"""
    k, o = base64.b64encode(FIRST), base64.b64encode(SECOND)
    for n in list(range(128)) + [0x80, 0x85, 0xa0, 0xc2, 0xef, 0xff]:
        b = bytes([n])
        yield from (b + k + b"\n" + o + b"\n",             # before a key
                    k[:20] + b + k[20:] + b"\n" + o,       # inside one
                    k + b + o + b"\n",                     # between two
                    b"# note" + b + o + b"\n" + k + b"\n",  # inside a comment
                    k + b"\n" + b + b"\n" + o + b"\n")     # on a line of its own


def mixed():
    k, o = base64.b64encode(FIRST), base64.b64encode(SECOND)
    pieces = [k, o, k[:-1], b"=", b"==", b"#", b"# ", b" ", b"\t", b"\n", b"\n", b"\n", b"\r", b"\r\n", b"\x0b",
              b"\x0c", b"\x1c", b"\x1d", b"\x1e", b"\x1f", b"x", b"abcd", b'"']
    rng = random.Random("key file on disk")
    for _ in range(500):
        yield b"".join(rng.choice(pieces) for _ in range(rng.randrange(1, 9)))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import crypto
    before = crypto.secrets
    crypto.secrets = Given()
    try:
        with tempfile.TemporaryDirectory() as folder:
            return rows(crypto, os.path.join(folder, "data_key"))
    finally:
        crypto.secrets = before


def rows(crypto, path):
    def put(data):
        with open(path, "wb") as f:
            f.write(data)

    def held():
        with open(path, "rb") as f:
            return f.read()

    def opened():
        try:
            return ",".join(key.hex() for key in crypto.Keyring(path)._read())
        except crypto.KeyError_:
            return "!"

    def text(data):
        return json.dumps(data.decode("latin-1"))

    files = list(dict.fromkeys(list(edited()) + list(every_byte()) + list(mixed())))   # none twice
    out = []
    for data in files:
        put(data)
        out.append(f"load\t{text(data)}\t{opened()}")
    for data in files:
        put(data)
        try:
            crypto.add_key(path)
        except ValueError:   # not ASCII: nothing is written
            assert held() == data
            out.append(f"add\t{text(data)}\t!\t!")
            continue
        out.append(f"add\t{text(data)}\t{text(held())}\t{opened()}")
    os.remove(path)
    assert crypto.make_key_file(path)
    out.append(f"make\t{text(held())}")
    return out
