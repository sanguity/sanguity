"""Encryption at rest: AES-256-GCM with keys from a key file kept apart from the data.

What it covers: every file Sanguity writes under DATA_DIR (imported documents, uploaded files, the setup build),
the database fields that hold health details or secrets (the records themselves, settings that name labs, document file names,
activity details, two-factor secrets, the pepper for password hashes), and everything the watch receiver writes under WATCH_DIR (its archive of uploads,
its database, kept in memory and saved as a sealed snapshot, and the daily.json the app reads; see
watch/receiver.py). So a copied data folder or a backup is unreadable without the key. Not covered: usernames and
profile names (identity, needed for sign-in and sorting), the original exports in RECORDS_DIR (your own files,
only read), and downloads from "Export everything" (portable on purpose). For a stolen disk, also use the
platform's disk encryption (ZFS, LUKS, FileVault, BitLocker).

The key file (SANGUITY_KEY_FILE, default auth/data_key, made on first start) holds one base64 key per line. The
first line encrypts; any line decrypts what was written with it, so a key can be rotated: add a new first line
(setup new-key), restart the app and the receiver (each re-encrypts its files with it as it starts), then drop
the old line.
server.manage reencrypt does the app's part with the app stopped; the receiver's files are re-encrypted only by the
receiver as it starts, so the old line goes only once it has restarted too (reencrypt says whether its files still
need it).
In phone mode (server/phone.py) there is no key file: the phone app hands its keys over at each start
(Keyring.hand_over), and a file is never read or made.

Formats (all carry the id of the key that wrote them, so the right line is used):
  file   b"SGE1" + key id (4) + nonce (12) + ciphertext + tag (16)
  field  "enc:1:" + base64 of the same, after the magic
  stream b"SGS1" + key id (4) + nonce prefix (7) + chunk size (4, big-endian), then chunks of that much plaintext
         (the last one shorter, possibly empty), each ciphertext + tag (16). A chunk's nonce is the prefix, its
         number (4, big-endian) and 1 for the last chunk or 0, and the header is its associated data, so chunks
         can't be reordered, dropped, cut short or moved to another file. For large files (uploads), written and
         read a chunk at a time (StreamWriter, iter_file) instead of whole.
Anything without the marker is plaintext from before encryption and is read as such, then encrypted by the
start-up migration.

Callers with a key of their own (off-site copies, the key envelope, server/offsite.py) pass key= to seal and keys=
({key id: key}) to open, explicitly: the formats are the same, the key file isn't read, plaintext without a marker is
refused instead of passed through, and such keys are never cached.
"""
import base64, contextlib, errno, hashlib, os, secrets, threading

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config

try:
    import fcntl
except ImportError:   # Windows (development only)
    fcntl = None

MAGIC, FIELD, STREAM = b"SGE1", "enc:1:", b"SGS1"
CHUNK = 1 << 20   # plaintext bytes per chunk of a stream


NOT_HANDED_SAID = "The app hasn't handed over the key."


class KeyError_(Exception):
    """The key file is missing, unreadable, or lacks the key some data was written with; or, in phone mode, no key was
    handed over."""


def _key_id(key):
    return hashlib.sha256(key).digest()[:4]


def key_id(key):
    """The 4-byte id a sealed file, field or stream carries for the key that wrote it."""
    return _key_id(key)


def _check_key(key):
    """An explicit key must be 32 bytes (AES-256); the message never holds the key."""
    if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
        raise ValueError("an AES-256 key is 32 bytes")


class Keyring:
    MOST = 64   # keys handed over at once: more is a mistake

    def __init__(self, path):
        self.path, self._keys, self._handed, self._lock = path, None, None, threading.Lock()

    def hand_over(self, keys):
        """The keys from the caller, a list of 32-byte ones, the first to encrypt with: from now on no file is read, and
        reset keeps them. None takes them back. Raises ValueError, which never holds a key, and changes nothing, unless
        they're 1 to MOST different keys."""
        if keys is not None:
            if not isinstance(keys, (list, tuple)) or not 1 <= len(keys) <= self.MOST:
                raise ValueError(f"hand over a list of 1 to {self.MOST} keys")
            for k in keys:
                _check_key(k)
            keys = [bytes(k) for k in keys]
            if len({_key_id(k) for k in keys}) != len(keys):
                raise ValueError("the keys handed over must be different ones")
        with self._lock:
            self._handed, self._keys = keys, None
            _ciphers.clear()

    def _read(self):
        """The key file's keys, in its order."""
        try:
            with open(self.path, encoding="ascii") as f:
                keys = [base64.b64decode(l.strip()) for l in f if l.strip() and not l.startswith("#")]
        except FileNotFoundError:
            raise KeyError_(f"No encryption key at {self.path}.") from None
        except (OSError, ValueError) as e:
            raise KeyError_(f"Can't read the encryption key at {self.path}: {e}") from None
        if not keys or any(len(k) != 32 for k in keys):
            raise KeyError_(f"{self.path} must hold one or more 256-bit keys, base64, one per line.")
        return keys

    def load(self):
        with self._lock:
            if self._keys is None:
                if self._handed is None and config.PHONE:
                    raise KeyError_(NOT_HANDED_SAID)
                keys = self._handed or self._read()
                self._keys = {_key_id(k): k for k in keys}
                self._current = keys[0]
            return self._current, self._keys

    def reset(self):
        with self._lock:
            self._keys = None
            _ciphers.clear()


keyring = Keyring(config.KEY_FILE)


def _locked(f):
    """Holds the file against other processes until it's closed. False where files can't be locked."""
    try:
        fcntl.flock(f, fcntl.LOCK_EX)
    except (AttributeError, OSError):   # Windows; a network mount without locks
        return False
    return True


def make_key_file(path, own=None):
    """Create a key file with one new key (mode 600). Returns True if it made one. A file with anything in it is kept; an
    empty one holds no key (a first start stopped before it wrote the key), so it gets one. Two starts at once end with
    one key: the second waits, and keeps the first's. A link isn't written through. own(path) gives the file to the
    user who reads it, before the key is in it: a start stopped in between leaves it empty, never a key its reader
    can't open."""
    if os.path.exists(path) and (os.path.getsize(path) or not os.path.isfile(path)):
        return False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    try:
        fd, new = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), True
    except FileExistsError:
        try:   # in its own place only: a link there is left as it is, never written through (#1523)
            fd, new = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)), False
        except OSError as e:
            if e.errno == errno.ELOOP:
                return False
            raise
    with os.fdopen(fd, "w", encoding="ascii") as f:
        if not _locked(f) and not new:
            return False   # another start may be writing its key into it
        if os.fstat(f.fileno()).st_size:
            return False
        if not new and hasattr(os, "fchmod"):   # (Windows before 3.13 has none, and no modes to set)
            os.fchmod(f.fileno(), 0o600)
        if own:
            own(path)
        f.write("# Sanguity's encryption key. Back this file up somewhere other than the data: without it, the\n"
                "# records, documents and backups can't be read. One key per line; the first one encrypts.\n")
        f.write(base64.b64encode(secrets.token_bytes(32)).decode() + "\n")
        f.flush()
        os.fsync(f.fileno())   # on disk before anything is sealed with it (#1523); made in place, so never over another's
    _sync_folder(path)
    return True


def replace_synced(f, tmp, path):
    """Rename tmp, written through the open file f, over path once its bytes are on disk (f is closed first), then the
    folder's record of the rename too, as server_settings._write does: a power cut seconds later leaves the old file or
    the new one whole, never an empty one that a database row or the key file's name points to (#1523)."""
    try:
        f.flush()
        os.fsync(f.fileno())
    finally:
        f.close()
    os.replace(tmp, path)
    _sync_folder(path)


def _sync_folder(path):
    """The folder's record of path (a new name, or a rename into it) on disk too."""
    with contextlib.suppress(OSError):   # (a folder can't be opened to sync everywhere, Windows among them)
        d = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)


def add_key(path):
    """Put a new key first in the key file (rotation); older keys stay for reading until re-encrypted."""
    with open(path, encoding="ascii") as f:
        lines = f.read().splitlines()
    comments = [l for l in lines if l.startswith("#")]
    keys = [l for l in lines if l.strip() and not l.startswith("#")]
    tmp = path + ".tmp"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)   # one left by a stop part-way (or a link put there) goes: the new file is made under it, never through it
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write("\n".join(comments + [base64.b64encode(secrets.token_bytes(32)).decode()] + keys) + "\n")
        replace_synced(f, tmp, path)


# ---------------------------------------------------------------- bytes and fields

def encrypted(data):
    return data[:4] == MAGIC


_ciphers = {}   # key -> AESGCM: made once per keyring key, as a database row is encrypted or decrypted one field at a time


def _cipher(key, cache=True):
    """An AESGCM for key: kept in _ciphers for the keyring's keys; a key passed explicitly (cache=False) gets a new one
    each time, so derived keys and the phrase key aren't left in a module dict."""
    if not cache:
        _check_key(key)
        return AESGCM(bytes(key))
    c = _ciphers.get(key)
    if c is None:
        c = _ciphers[key] = AESGCM(key)
    return c


def _lookup(keys, kid):
    """The key for id kid: from keys when given ({id: key}), else from the key file. Returns (key, cache)."""
    if keys is None:
        key, cache = keyring.load()[1].get(kid), True
        where = "isn't in the key file"
    else:
        key, cache = keys.get(kid), False
        where = "isn't among the keys given"
    if key is None:
        raise KeyError_(f"This was encrypted with a key that {where}.")
    return key, cache


def _seal(data, key=None):
    if key is None:
        key, cache = keyring.load()[0], True
    else:
        cache = False
    cipher = _cipher(key, cache)
    nonce = secrets.token_bytes(12)
    return _key_id(key) + nonce + cipher.encrypt(nonce, data, None)   # ciphertext, then the 16-byte tag


def _open(blob, keys=None):
    key, cache = _lookup(keys, blob[:4])
    cipher = _cipher(key, cache)
    try:
        return cipher.decrypt(blob[4:16], blob[16:], None)
    except (InvalidTag, ValueError):
        raise KeyError_("Encrypted data failed its integrity check (damaged, or not made with this key).") from None


def seal(data, key=None):
    return MAGIC + _seal(data, key)


def unseal(data, keys=None):
    """Plaintext of a sealed blob; anything without the marker is returned as it is, unless keys are given."""
    if encrypted(data):
        return _open(data[4:], keys)
    if keys is not None:
        raise KeyError_("Not an encrypted file.")
    return data


def current_key_id():
    return _key_id(keyring.load()[0])


def needs_resealing(data):
    """Plaintext, or sealed with an older key."""
    return not encrypted(data) or data[4:8] != current_key_id()


def utf8(text):
    """text as UTF-8, a lone surrogate in it (JSON's "\\ud800" read from a file: a portal's message cut mid-emoji) written
    as U+FFFD, the replacement character, where encoding it would fail (#1892). A surrogate pair is the character it
    makes; valid text is encoded as it is. For records read from files and sources (and records._enc's safety net
    under them); text a person types in is refused with a 400 before it's written (records.typed, main.unsavable_text,
    #1561)."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")


def mended(value):
    """value (str, dict, list or tuple of them, or other values left as they are) with each text's lone surrogates
    U+FFFD (utf8), for a read's records whose JSON couldn't be encoded (#1892)."""
    if isinstance(value, str):
        return utf8(value).decode("utf-8")
    if isinstance(value, dict):
        return {mended(k): mended(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(mended(v) for v in value)
    return value


def enc(text, mend=False):
    """A text field, encrypted (None stays None). mend: a lone surrogate written as U+FFFD (utf8), not refused."""
    if text is None:
        return None
    return FIELD + base64.b64encode(_seal(utf8(text) if mend else text.encode("utf-8"))).decode()


def dec(text):
    """A text field's plaintext; values from before encryption pass through."""
    if not isinstance(text, str) or not text.startswith(FIELD):
        return text
    return _open(base64.b64decode(text[len(FIELD):])).decode("utf-8")


def keyed_name(text):
    """A file name for text that doesn't reveal it (HMAC-SHA256 with a key derived from the current data key)."""
    import hmac
    sub = hashlib.sha256(b"sanguity file names\x00" + keyring.load()[0]).digest()
    return hmac.new(sub, text.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def has_key(kid):
    """Whether the key file has the key of that id."""
    return kid in keyring.load()[1]


def field_key_id(text):
    """The id of the key a sealed text field says it was sealed with; b"" where that can't be read."""
    try:
        return base64.b64decode(text[len(FIELD):])[:4]
    except ValueError:
        return b""


def field_needs_resealing(text):
    if not isinstance(text, str):
        return False
    return not text.startswith(FIELD) or base64.b64decode(text[len(FIELD):])[:4] != current_key_id()


# ---------------------------------------------------------------- files

def read_file(path):
    with open(path, "rb") as f:
        if f.read(4) == STREAM:
            f.seek(0)
            return b"".join(_stream_chunks(f))
        f.seek(0)
        return unseal(f.read())


def write_file(path, data):
    """Write sealed bytes atomically (mode 600), through a temporary name of its own beside path (still ending in
    ".tmp", which the at-rest walk and backups leave out), so two writers of one file can't take each other's (#521)."""
    tmp = f"{path}.{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(seal(data))
            replace_synced(f, tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)
        raise


def file_is_encrypted(path):
    """Sealed whole (SGE1) or as a stream (SGS1)."""
    try:
        with open(path, "rb") as f:
            return f.read(4) in (MAGIC, STREAM)
    except OSError:
        return False


def file_is_current(head):
    """The first 8 bytes of a file say it's sealed, either way, with the current key."""
    return head[:4] in (MAGIC, STREAM) and head[4:8] == current_key_id()


def plain_size(path):
    """A sealed file's plaintext size, from its size and its first 19 bytes (documents 1: the Documents list says
    each one's size without reading 1,000 files): SGE1 is the plaintext and 36 bytes (marker, key id, nonce, tag);
    SGS1 a 19-byte head, then chunks of its chunk size, each with a 16-byte tag, the last one shorter (or empty).
    A file from before encryption is its own size; None when it can't be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(19)
            size = os.fstat(f.fileno()).st_size
    except OSError:
        return None
    if head[:4] == MAGIC:
        return max(0, size - 36)
    if head[:4] == STREAM and len(head) == 19:
        body, chunk = size - 19, int.from_bytes(head[15:19], "big")
        n = max(1, -(-body // (chunk + 16)))
        return max(0, body - 16 * n)
    return size


# ---------------------------------------------------------------- streams (large files, a chunk at a time)

def _nonce(prefix, n, last):
    return prefix + n.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


class StreamWriter:
    """Write a file sealed as a stream, atomically (mode 600): to path + ".tmp", which replaces path on close().
    As a context manager, an exception leaves nothing behind. size: plaintext bytes written so far."""

    def __init__(self, path, chunk=CHUNK, key=None):
        if key is None:
            key, cache = keyring.load()[0], True
        else:
            cache = False
        self.path, self.chunk, self.size, self._n, self._buf = path, chunk, 0, 0, bytearray()
        self._cipher, self._prefix = _cipher(key, cache), secrets.token_bytes(7)
        self._head = STREAM + _key_id(key) + self._prefix + chunk.to_bytes(4, "big")
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self._f = os.fdopen(fd, "wb")
        self._f.write(self._head)

    def _emit(self, data, last):
        self._f.write(self._cipher.encrypt(_nonce(self._prefix, self._n, last), bytes(data), self._head))
        self._n += 1

    def write(self, data):
        self._buf += data
        self.size += len(data)
        while len(self._buf) > self.chunk:   # keep the remainder: the last chunk is only known at close()
            self._emit(self._buf[:self.chunk], False)
            del self._buf[:self.chunk]

    def close(self):
        try:
            self._emit(self._buf, True)
            self._buf.clear()
            replace_synced(self._f, self.path + ".tmp", self.path)
        except BaseException:   # (a disk that fills or fails as it's written: nothing half-written left behind)
            self.abort()
            raise

    def abort(self):
        self._f.close()
        try:
            os.remove(self.path + ".tmp")
        except FileNotFoundError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, kind, *exc):
        self.abort() if kind else self.close()


def _stream_chunks(f, keys=None):
    head = f.read(19)
    if len(head) < 19 or head[:4] != STREAM:
        raise KeyError_("Not an encrypted stream.")
    key, cache = _lookup(keys, head[4:8])
    cipher, prefix, size = _cipher(key, cache), head[8:15], int.from_bytes(head[15:19], "big") + 16
    n, block = 0, f.read(size)
    while True:
        after = f.read(size) if len(block) == size else b""
        last = not after
        try:
            yield cipher.decrypt(_nonce(prefix, n, last), block, head)
        except (InvalidTag, ValueError):
            raise KeyError_("Encrypted data failed its integrity check (damaged, cut short, or not made with this "
                            "key).") from None
        if last:
            return
        block, n = after, n + 1


def iter_file(path, size=CHUNK, keys=None):
    """A file's plaintext, a piece at a time: a stream chunk by chunk, a whole-sealed file in one piece, and
    plaintext (from before encryption) as it is. With keys ({id: key}), those instead of the key file, and
    plaintext is refused."""
    with open(path, "rb") as f:
        magic = f.read(4)
        f.seek(0)
        if magic == STREAM:
            yield from _stream_chunks(f, keys)
        elif magic == MAGIC:
            yield unseal(f.read(), keys)
        elif keys is not None:
            raise KeyError_("Not an encrypted file.")
        else:
            while piece := f.read(size):
                yield piece


def reseal_stream(path):
    """Re-encrypt a file as a stream with the current key (after a key rotation, or from another format)."""
    with StreamWriter(path) as w:
        for piece in iter_file(path):
            w.write(piece)


def decrypt_to(path, dest):
    """Write path's plaintext to dest (mode 600), a piece at a time."""
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        for piece in iter_file(path):
            out.write(piece)
