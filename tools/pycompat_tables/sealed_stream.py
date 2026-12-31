"""sealed_stream: what server/crypto.py's streams and files write and open, with made-up keys and each nonce prefix
counted up, so that the table is the same each time. A line's first column says what it is:

  key     current or older, the key (made up)
  stream  which key, the chunk size, the plaintext, the stream StreamWriter writes of it
  large   which key, the chunk size, how many bytes of 0x01, the nonce prefix, the SHA-256 of the stream
  open    a stream, whole or damaged; the plaintext of the chunks given before it ends or is refused; ok, or why it is
          refused: !notstream, !unknown, !damaged
  file    a file's bytes, what read_file gives of them; ok, or why not, as above
  size    a file's length, its first 19 bytes, what plain_size says
  reseal  a file's bytes, what key rotation (atrest._reseal) leaves of them; ok, or why it can't be read, as above

Bytes are hex."""
import hashlib, io, os, sys, tempfile

CRATE = "vault"

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CURRENT = bytes(range(32))                                # made-up keys
OLDER = hashlib.sha256(b"made-up key 1").digest()
UNKNOWN = hashlib.sha256(b"made-up key 2").digest()
KEYS = {"current": CURRENT, "older": OLDER}
MIB = 1 << 20
SIZES = (0, 1, 16, 17, 32)          # at chunk 16
LARGE = (MIB - 1, MIB, 2 * MIB + 1)   # at chunk 1 MiB
PREFIX = bytes(range(1, 8))         # of the streams put together here


class Counted:
    """In place of crypto's secrets: each token_bytes is the next number"""

    def __init__(self):
        self.n = 0

    def token_bytes(self, size):
        self.n += 1
        return self.n.to_bytes(size, "big")

    def token_hex(self, size):
        return self.token_bytes(size).hex()


def plain(size):
    return bytes(i % 251 for i in range(size))


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import atrest, crypto
    before = crypto.secrets, crypto.keyring
    crypto.secrets, crypto.keyring = Counted(), crypto.Keyring(os.devnull)
    try:
        crypto.keyring.hand_over([CURRENT, OLDER])
        with tempfile.TemporaryDirectory() as folder:
            return rows(crypto, atrest, os.path.join(folder, "made_up"))
    finally:
        crypto.secrets, crypto.keyring = before
        crypto._ciphers.clear()


def written(crypto, path, data, chunk, key):
    with crypto.StreamWriter(path, chunk=chunk, key=key) as w:
        w.write(data)
    with open(path, "rb") as f:
        return f.read()


def put_together(crypto, chunks, size=16, key=CURRENT):
    """A stream of these chunks, each (plaintext, its number, 1 if it says it is the last), as no writer need make one"""
    head = crypto.STREAM + crypto.key_id(key) + PREFIX + size.to_bytes(4, "big")
    cipher = crypto._cipher(key, False)
    return head + b"".join(cipher.encrypt(crypto._nonce(PREFIX, n, bool(last)), data, head) for data, n, last in chunks)


def why(error):
    said = str(error)
    for words, kind in (("Not an encrypted stream", "!notstream"), ("isn't", "!unknown"), ("integrity", "!damaged")):
        if words in said:
            return kind
    raise error


def opened(crypto, sealed):
    """(what _stream_chunks gives, how it ends)"""
    got = []
    try:
        for piece in crypto._stream_chunks(io.BytesIO(sealed), keys={crypto.key_id(k): k for k in KEYS.values()}):
            got.append(piece)
    except crypto.KeyError_ as e:
        return b"".join(got), why(e)
    return b"".join(got), "ok"


def damaged(crypto, path):
    """Streams to open: whole ones, every kind of damage, and shapes no writer makes"""
    three = written(crypto, path, plain(40), 16, CURRENT)   # chunks of 16, 16 and 8
    full = written(crypto, path, plain(48), 16, CURRENT)    # three full ones
    head, a, b, c = three[:19], three[19:51], three[51:83], three[83:]
    for good in (three, full):
        yield good
        yield from (good[:cut] for cut in range(len(good)))
    yield from (three[:at] + bytes([three[at] ^ 1]) + three[at + 1:] for at in range(len(three)))
    yield from (head + b + a + c, head + a + c + b, head + c + b + a, head + a + b, head + a + c, head + b + c,
                head + a + a + b + c, head + a + b + c + c, head + a + b + b + c, three + c, three + b"\0",
                three + bytes(16), three + three[19:], full + full[-32:], head)
    p = plain(32)
    x, y = p[:16], p[16:]
    for chunks in ([(x, 0, 1), (y, 1, 0)], [(x, 0, 1), (y, 1, 1)], [(x, 0, 0), (y, 1, 0)], [(x, 1, 0), (y, 0, 1)],
                   [(x, 0, 0), (y, 0, 1)], [(x, 0, 0), (y, 2, 1)],
                   [(x, 0, 0), (b"", 1, 1)],                 # an empty last chunk after a full one
                   [(x[:8], 0, 0), (y, 1, 1)],               # a short chunk that isn't the last
                   [(x + y, 0, 1)], [(x, 0, 1)], [(b"", 0, 1)], [(b"", 0, 0)]):
        yield put_together(crypto, chunks)
    for size in (1, 17, MIB, MIB + 1, 0xFFFFFFFF):   # chunk sizes no writer was given, one short chunk each
        yield put_together(crypto, [(plain(1), 0, 1)], size)
    yield put_together(crypto, [(b"", 0, 1)], 0)
    yield put_together(crypto, [(b"", 0, 0), (b"", 1, 1)], 0)
    yield put_together(crypto, [(x, 0, 0), (y, 1, 1)], key=OLDER)
    yield put_together(crypto, [(x, 0, 1)], key=UNKNOWN)
    yield three[:4] + crypto.key_id(OLDER) + three[8:]   # another key's id in place of the writer's
    for start in (b"", b"S", b"SGS", b"SGS1", b"SGE1", b"sgs1", b"SGS2"):
        yield start
        yield start + three[4:]
    yield crypto.seal(b"made up")


def sizes():
    """(length, first bytes) of files whose plaintext size is asked for"""
    def sgs(chunk):
        return b"SGS1" + bytes(4) + PREFIX + chunk.to_bytes(4, "big")

    for length in range(0, 140):
        yield length, sgs(16)
    for chunk in (1, 16, MIB):
        for n in (0, 1, 2, 3, 4097):
            for over in (-17, -16, -1, 0, 1, 16, 17):
                if 19 + n * (chunk + 16) + over >= 0:
                    yield 19 + n * (chunk + 16) + over, sgs(chunk)
    for chunk in (0, MIB + 1, 0xFFFFFFFF):
        for length in (19, 35, 1000, 5 * MIB):
            yield length, sgs(chunk)
    for start in (b"SGE1", b"SGS2", b"%PDF", b"made up, never sealed"):
        for length in (0, 3, 4, 18, 19, 35, 36, 37, 1000, 5 * MIB, 2 ** 33):
            yield length, start + bytes(19 - min(19, len(start)))


def rows(crypto, atrest, path):
    out = [f"key\t{name}\t{key.hex()}" for name, key in KEYS.items()]
    for name, key in KEYS.items():
        for size in SIZES:
            data = plain(size)
            out.append(f"stream\t{name}\t16\t{data.hex()}\t{written(crypto, path, data, 16, key).hex()}")
    for size in LARGE:
        sealed = written(crypto, path, b"\x01" * size, crypto.CHUNK, CURRENT)
        out.append(f"large\tcurrent\t{crypto.CHUNK}\t{size}\t{sealed[8:15].hex()}\t{hashlib.sha256(sealed).hexdigest()}")
    for sealed in dict.fromkeys(damaged(crypto, path)):
        got, how = opened(crypto, sealed)
        out.append(f"open\t{sealed.hex()}\t{got.hex()}\t{how}")

    stream = written(crypto, path, plain(40), 16, OLDER)
    whole = crypto.seal(plain(40))
    files = [stream, stream[:-1], stream[:19], stream[:18], stream[:4], written(crypto, path, b"", 16, CURRENT),
             whole, whole[:-1], whole[:4], crypto.seal(b""), crypto.seal(b"made up", UNKNOWN),
             b"", b"S", b"SGS", b"SGE", b"SGS2 made up", b"%PDF-1.4 made up", plain(100)]
    for data in files:
        with open(path, "wb") as f:
            f.write(data)
        try:
            got, how = crypto.read_file(path), "ok"
        except crypto.KeyError_ as e:
            got, how = b"", why(e)
        out.append(f"file\t{data.hex()}\t{got.hex()}\t{how}")

    for length, start in dict.fromkeys(sizes()):
        head = start[:min(19, length)]
        with open(path, "wb") as f:
            f.write(head)
            f.truncate(length)
        out.append(f"size\t{length}\t{head.hex()}\t{crypto.plain_size(path)}")
    out += resealed(crypto, atrest, path)
    # written last, so that the nonce prefixes of the rows before stay as they were
    for sealed in many_chunks(crypto, path):
        got, how = opened(crypto, sealed)
        out.append(f"open\t{sealed.hex()}\t{got.hex()}\t{how}")
    return out


def many_chunks(crypto, path):
    """A stream of 300 chunks of one byte, and the same with chunk 0 where chunk 256 stood: their numbers differ above
    the lowest byte alone, so it opens only where the whole number is in the nonce"""
    sealed = written(crypto, path, plain(300), 1, CURRENT)
    at, size = 19 + 256 * 17, 17
    yield sealed
    yield sealed[:at] + sealed[19:19 + size] + sealed[at + size:]


def resealed(crypto, atrest, path):
    """Every form a file may have, readable and not, through key rotation's _reseal, told the form as atrest tells it"""
    stream = written(crypto, path, plain(40), 16, OLDER)
    crypto.keyring.hand_over([OLDER])
    whole = crypto.seal(plain(40))
    crypto.keyring.hand_over([CURRENT, OLDER])
    files = [stream, written(crypto, path, plain(40), 16, CURRENT), written(crypto, path, b"", 16, OLDER),
             whole, crypto.seal(plain(40)), crypto.seal(b""),
             b"", b"S", b"SGS", b"SGE", b"SGS2 made up", b"%PDF-1.4 made up", plain(100),
             stream[:-1], stream[:19], stream[:18], stream[:4], written(crypto, path, plain(1), 16, UNKNOWN),
             whole[:-1], whole[:4], crypto.seal(b"made up", UNKNOWN)]
    out = []
    for data in files:
        with open(path, "wb") as f:
            f.write(data)
        try:
            atrest._reseal(path, data[:4] == crypto.STREAM)
            how = "ok"
        except crypto.KeyError_ as e:
            how = why(e)
        with open(path, "rb") as f:
            out.append(f"reseal\t{data.hex()}\t{f.read().hex()}\t{how}")
    return out
