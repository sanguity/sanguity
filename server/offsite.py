"""Off-site backups (#156): sealing a local backup again before it leaves this machine, and opening it back.

Slice 1 was library-only. Slice 2 adds the tables (db.SCHEMA, step OFF), the install settings (settings.py, section
"offsite", changed only on their own page) and the meta keys' names (below), kept as today's by a restore (backup.py)
and resealed after a rotation (atrest). Slice 3 adds the S3 target (offsite_s3.py) and the off-site thread
(offsite_jobs.py), which call this module; it still has no network, no logs and no clock of its own. Nothing here
makes an outside request, imports a network module or server/net.py, logs, or prints. Every error message is a fixed
sentence, raised `from None`, and never holds a key, a key's hex or base64, or anything derived from one.

Formats: only crypto's existing ones, unchanged on disk, with a key of their own passed explicitly (never cached):
  copy   an SGS1 stream (see crypto) of the local backup's bytes, chunk size crypto.CHUNK, under K_out.
  key envelope  SGE1 under K_phrase of JSON {"format": 1, "keys": [base64, ...], "updated": int, "writer": str}
         (compact, keys sorted): the data keys a copy may need, so the phrase alone can open every copy. Stored as
         sanguity-keys.sge, or sanguity-keys-<n>.sge where old objects can't be overwritten (the highest n is newest).
The local backup inside is an ordinary one: its fields and files are still sealed with the data key, as today.

Keys (derived when needed, never stored):
  K_out = HKDF-SHA256(data key, length 32, salt none, info b"sanguity offsite v1"), so the data key alone can't open a
          copy and a copy's key id (crypto.key_id(K_out)) says nothing about the data key's own id.
  K_phrase = scrypt(the phrase's 16 bytes, salt b"sanguity recovery v1", n 2^15, r 8, p 1, length 32), with
          cryptography's Scrypt (hashlib's refuses that cost under OpenSSL's default memory limit). The salt is fixed:
          the input is 128 generated bits, and recovery would have no way to find another. A wrong phrase is known
          from the envelope's key id before anything is decrypted.
What is stored: meta offsite.secret, offsite.recovery, offsite.keys and offsite.hostkey, sealed with crypto.enc under
the current data key; offsite.uid, plain. offsite.secret is JSON {"access_key_id", "secret"} (S3's sign-in; compact,
keys sorted), written by set_storage_secret; offsite.recovery the phrase's 16 bytes in base64, by set_recovery_entropy;
offsite.keys by remember_keys; offsite.uid 32 lower-case hex, made by install_uid the first time the off-site thread
needs it; offsite.lockMost, plain JSON {"days", "until"}: the longest lock a copy was sent under and when the last such
lock ends (note_lock, lock_most; slice 4). Data keys stay in the key file, as today.

Writer lease: an envelope names the install that wrote it and when (epoch seconds, passed in by the caller). Another
install's envelope younger than LEASE (or dated in the future) holds off this one's deletes.

Recovery phrase: 16 random bytes (128 bits) written as 10 words of EFF's large wordlist (server/wordlist/, CC BY 3.0),
a base-7776 number, most significant word first, as in diceware: an encoding, not cryptography. Ten words could hold
about 129.25 bits, so a 10-word value of 2^128 or more is refused as not a phrase, which catches many typos.
PhraseError names a word's position, never the word.

Names: a copy of sanguity-backup-YYYYMMDD-HHMMSS.tar.gz is stored as the same name plus ".sge"; check_name binds that
name to the backup's manifest, so a copy renamed or swapped at the provider is refused.

Nothing behind a refusal: a refusal is never raised inside an except block. `from None` only hides the exception being
handled from display; it stays in the new one's __context__, and a JSONDecodeError's doc or a UnicodeDecodeError's
object is the whole decrypted body, keys included. So each failure is caught, and the refusal raised after the block.

Unsealing fails closed: the plaintext goes to dest + ".part" (mode 600, made new), which becomes dest only after the
last chunk authenticates; on any failure nothing is left behind and Refused is raised. place() puts a backup brought back
in place, never over a file.
"""
import base64, binascii, contextlib, datetime, functools, hashlib, itertools, json, os, re, secrets, shutil, tempfile
from collections import namedtuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import clock, crypto

INFO = b"sanguity offsite v1"
_BACKUP = re.compile(r"^sanguity-backup-\d{8}-\d{6}\.tar\.gz$")   # backup.NAME (a test pins that they agree)
NAME = re.compile(r"^sanguity-backup-\d{8}-\d{6}\.tar\.gz\.sge$")
SUFFIX = ".sge"
_HEAD = 19   # SGS1: magic (4), key id (4), nonce prefix (7), chunk size (4)
_STAMP = re.compile(r"^sanguity-backup-(\d{8}-\d{6})\.tar\.gz(?:\.sge)?$")
PHRASE_BYTES, PHRASE_WORDS, BASE = 16, 10, 7776
_WORDLIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wordlist", "eff-large.txt")
_LINE = re.compile(r"(\d{5})\t([a-z]+(?:-[a-z]+)*)")
_NUMBER = re.compile(r"\d+\.?")   # "1", "3.": a sheet's numbering, dropped
PHRASE_SALT = b"sanguity recovery v1"   # fixed: the input is 128 generated bits, and recovery couldn't find another
SCRYPT = {"n": 2**15, "r": 8, "p": 1}
ENVELOPE_FORMAT = 1
ENVELOPE = re.compile(r"^sanguity-keys(?:-([1-9]\d{0,8}))?\.sge$")
LEASE = 7 * 86400   # seconds another install's envelope holds off this one's deletes
CALENDAR_END = 253370764800   # seconds: 1 January 9999, where dates stop being dates (a listing date past it is refused)
MOST_KEYS = 64
_ENVELOPE_MOST = 1 << 16   # bytes: 64 keys come to about 3.5 KB sealed, so anything this big isn't an envelope
_SGE_HEAD, _SGE_LEAST = 8, 4 + 4 + 12 + 16   # SGE1: magic (4), key id (4); then nonce (12), ciphertext, tag (16)

Sealed = namedtuple("Sealed", "size sha256 key_id")   # the sealed file's size, SHA-256 (hex), outer key id (8 hex)


class Refused(Exception):
    """An off-site copy that can't be opened, or isn't the backup its name says. The message is one of these."""
    NOT_SEALED = "This off-site copy isn't one Sanguity sealed."
    NO_KEY = "This off-site copy was sealed with a key this install doesn't have."
    DAMAGED = "This off-site copy failed its integrity check: it is damaged, cut short or was changed."
    OTHER_BACKUP = "This copy holds a different backup than its name says."
    ENVELOPE_DAMAGED = "The key envelope at this target failed its integrity check."
    SECRET_UNREADABLE = "The off-site storage's sign-in can't be read: enter it again."   # (meta offsite.secret, slice 3)
    PHRASE_UNREADABLE = "The recovery phrase kept for off-site copies can't be read: make a new one."   # (offsite.recovery)


class WrongPhrase(Refused):
    """A recovery phrase that isn't the one the key envelope was sealed under."""
    MESSAGE = "Those words don't open the key envelope at this target."

    def __init__(self, message=MESSAGE):
        super().__init__(message)


# ---------------------------------------------------------------- the outer key

def outer_key(data_key):
    """K_out for a data key (32 bytes); ValueError otherwise, without the key in the message."""
    crypto._check_key(data_key)
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=INFO).derive(bytes(data_key))


def outer_key_id(data_key):
    """The id (8 lower-case hex) a copy sealed under data_key's outer key carries."""
    return crypto.key_id(outer_key(data_key)).hex()


# ---------------------------------------------------------------- names

def _match(pattern, name):
    return isinstance(name, str) and pattern.fullmatch(name) is not None   # fullmatch: no trailing newline slips by


def object_name(backup_name):
    """The name a backup's copy is stored under off-site."""
    if not _match(_BACKUP, backup_name):
        raise ValueError("That isn't a backup's name.") from None
    return backup_name + SUFFIX


def backup_name(object_name):
    """The backup's name for a copy's object name."""
    if not _match(NAME, object_name):
        raise ValueError("That isn't an off-site copy's name.") from None
    return object_name[:-len(SUFFIX)]


def check_name(name, manifest):
    """Refuse a copy whose backup's manifest wasn't written at the time its name says. name: an object name or a
    backup name (ValueError for anything else). The digits are compared as written, never as epoch values, so a
    machine in another time zone gives the same answer."""
    if not (_match(_BACKUP, name) or _match(NAME, name)):
        raise ValueError("That isn't a backup's or an off-site copy's name.") from None
    want = _STAMP.fullmatch(name).group(1)
    got = None
    try:
        got = datetime.datetime.fromisoformat(manifest["created"]).strftime("%Y%m%d-%H%M%S")
    except (KeyError, TypeError, ValueError, IndexError):
        pass   # (refused below, outside the except block)
    if got != want:
        raise Refused(Refused.OTHER_BACKUP) from None


# ---------------------------------------------------------------- sealing and unsealing

def seal_file(src, dest, data_key=None):
    """Seal the local backup src as an off-site copy at dest (mode 600, atomically), under the outer key of data_key
    (default: the key file's current key). The SHA-256 is read back from dest, so it covers the bytes on disk."""
    if not _match(_BACKUP, os.path.basename(src)):
        raise ValueError("Only a backup can be sealed as an off-site copy.") from None
    if os.path.realpath(dest) in (os.path.realpath(src), os.path.realpath(src) + ".tmp"):   # never over the backup
        raise ValueError("An off-site copy can't be written over the backup it seals.") from None
    if data_key is None:
        data_key = crypto.keyring.load()[0]
    key = outer_key(data_key)
    with open(src, "rb") as f, crypto.StreamWriter(dest, chunk=crypto.CHUNK, key=key) as w:
        while piece := f.read(crypto.CHUNK):
            w.write(piece)
    h, size = hashlib.sha256(), 0
    with open(dest, "rb") as f:
        while piece := f.read(crypto.CHUNK):
            h.update(piece)
            size += len(piece)
    return Sealed(size, h.hexdigest(), crypto.key_id(key).hex())


def _candidates(data_keys):
    """{outer key id: [K_out, ...]}: several data keys can share an outer key id (a 2^-32 chance per pair), so each is
    kept and tried. Anything that isn't a 32-byte key can't have sealed a copy and is left out."""
    if data_keys is None:
        try:
            data_keys = list(crypto.keyring.load()[1].values())
        except crypto.KeyError_:
            data_keys = []
    out = {}
    for dk in data_keys:
        try:
            ko = outer_key(dk)
        except (ValueError, TypeError):
            continue
        same = out.setdefault(crypto.key_id(ko), [])
        if ko not in same:
            same.append(ko)
    return out


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _discard(out, part):
    """Close and remove a .part file after a failure. An OSError from close() (a full disk) is dropped, so it never
    replaces the failure being handled, and a refused candidate key still lets the next one be tried."""
    try:
        with contextlib.suppress(OSError):
            out.close()
    finally:
        _remove(part)


def unseal_file(src, dest, data_keys=None):
    """Open the off-site copy src into dest, the local backup it holds (mode 600), and return the outer key id (hex).
    data_keys: the data keys to try (default: every key in the key file). FileExistsError if dest (or dest + ".part")
    is already there; Refused, with nothing left behind, for anything that isn't a whole, unchanged copy sealed under
    one of those keys. OSError (a missing source, a full disk) propagates as itself, not as Refused."""
    if os.path.lexists(dest):
        raise FileExistsError(17, "There's already a file where the copy would be opened.", dest) from None
    part = dest + ".part"
    with open(src, "rb") as f:
        head = f.read(_HEAD)
        if len(head) < _HEAD or head[:4] != crypto.STREAM:
            raise Refused(Refused.NOT_SEALED) from None
        if int.from_bytes(head[15:19], "big") != crypto.CHUNK:   # before any read past the header (a hostile size)
            raise Refused(Refused.DAMAGED) from None
        candidates = _candidates(data_keys).get(head[4:8])
        if not candidates:
            raise Refused(Refused.NO_KEY) from None
        for key in candidates:   # each with its own call, its keys dict holding that key alone: GCM decides
            f.seek(0)
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # (one already there isn't ours: left)
            out = os.fdopen(fd, "wb")
            try:
                for piece in crypto._stream_chunks(f, keys={head[4:8]: key}):
                    out.write(piece)
            except (crypto.KeyError_, InvalidTag, ValueError):
                _discard(out, part)
                continue
            except BaseException:
                _discard(out, part)
                raise
            try:
                crypto.replace_synced(out, part, dest)
            except BaseException:
                _discard(out, part)
                raise
            return head[4:8].hex()
    raise Refused(Refused.DAMAGED) from None


def sha256_of(path):
    """The SHA-256 (hex) of the file at path."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while piece := f.read(1 << 20):
            h.update(piece)
    return h.hexdigest()


WORK = ".sanguity-offsite-"   # backup.OFFSITE_WORK (a test pins that they agree): a folder so named is cleared at start-up


def place(local, dest):
    """local put at dest, never over a file there: "placed", or "same" / "different" for what's there already.
    Linked (local is in the run's folder, beside it), else copied into a folder of its own beside dest and renamed
    over dest, first taken with an empty file (O_EXCL), as a rename alone would go over a file. A kill between those
    two leaves the empty file: no backup is empty, so the next place() goes over it."""
    def here():
        return "same" if os.path.isfile(dest) and not os.path.islink(dest) and sha256_of(dest) == sha256_of(local) else "different"

    def only_taken():
        return os.path.isfile(dest) and not os.path.islink(dest) and os.path.getsize(dest) == 0
    if os.path.lexists(dest) and not only_taken():
        return here()
    os.chmod(local, 0o600)
    if not os.path.lexists(dest):
        try:
            os.link(local, dest)
            return "placed"
        except FileExistsError:
            return here()
        except OSError:   # (another file system, or one without links)
            pass
    with tempfile.TemporaryDirectory(prefix=WORK, dir=os.path.dirname(dest) or ".") as work:
        part = os.path.join(work, os.path.basename(dest))
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(local, "rb") as src, os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.close(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))   # the name taken, never over a file
        except FileExistsError:
            if not only_taken():
                return here()
        try:
            os.replace(part, dest)
        except BaseException:
            if only_taken():
                os.remove(dest)
            raise
    return "placed"


# ---------------------------------------------------------------- the recovery phrase

class PhraseError(ValueError):
    """Words that aren't a recovery phrase. The message names a word's position, never the word."""


@functools.cache
def words():
    """The 7,776 recovery words, in the list's order (EFF's large wordlist, as published)."""
    text = None
    try:
        with open(_WORDLIST, "rb") as f:
            text = f.read().decode("ascii")
    except (OSError, UnicodeDecodeError):
        pass
    if text is None:
        raise RuntimeError("the recovery wordlist is damaged") from None
    lines = text.split("\n")
    dice = ("".join(d) for d in itertools.product("123456", repeat=5))
    out = []
    if lines[-1] == "":
        lines.pop()
        for line, want in zip(lines, dice):
            m = _LINE.fullmatch(line)
            if m is None or m.group(1) != want:
                break
            out.append(m.group(2))
    if len(lines) != BASE or len(out) != BASE or len(set(out)) != BASE:
        raise RuntimeError("the recovery wordlist is damaged") from None
    return tuple(out)


@functools.cache
def _index():
    return {w: i for i, w in enumerate(words())}


def words_of(entropy):
    """The 10 words for 16 bytes: the bytes as one big-endian number, written in base 7776, most significant first."""
    if not isinstance(entropy, (bytes, bytearray)) or len(entropy) != PHRASE_BYTES:
        raise ValueError("A recovery phrase is made from 16 bytes.") from None
    n, w, out = int.from_bytes(entropy, "big"), words(), []
    for _ in range(PHRASE_WORDS):
        n, d = divmod(n, BASE)
        out.append(w[d])
    return out[::-1]


def entropy_of(text):
    """The 16 bytes a recovery phrase stands for. text: the phrase as typed (any case; words split by spaces, line
    breaks or commas; a sheet's numbers such as "1" or "3." left out) or a sequence of words. PhraseError otherwise."""
    if not isinstance(text, str):
        text = list(text)
        if not all(isinstance(x, str) for x in text):
            raise TypeError("A recovery phrase is words.") from None
        text = " ".join(text)
    tokens = [t for t in re.split(r"[\s,]+", text.casefold()) if t and not _NUMBER.fullmatch(t)]
    if len(tokens) != PHRASE_WORDS:
        raise PhraseError(f"A recovery phrase is 10 words; that was {len(tokens)}.") from None
    index, n = _index(), 0
    for k, t in enumerate(tokens, 1):
        d = index.get(t)
        if d is None:
            raise PhraseError(f"Word {k} isn't one of the recovery words.") from None
        n = n * BASE + d
    if n >= 1 << (8 * PHRASE_BYTES):
        raise PhraseError("Those words aren't a recovery phrase: check them against the sheet.") from None
    return n.to_bytes(PHRASE_BYTES, "big")


def new_phrase():
    """(16 random bytes, their 10 words)."""
    entropy = secrets.token_bytes(PHRASE_BYTES)
    return entropy, words_of(entropy)


def positions():
    """Two different word positions (1-10), sorted, to ask for back when the phrase is confirmed."""
    return tuple(sorted(secrets.SystemRandom().sample(range(1, PHRASE_WORDS + 1), 2)))


# ---------------------------------------------------------------- the key envelope

def _check_entropy(entropy):
    if not isinstance(entropy, (bytes, bytearray)) or len(entropy) != PHRASE_BYTES:
        raise ValueError("A recovery phrase is made from 16 bytes.") from None


def phrase_key(entropy):
    """K_phrase: scrypt (RFC 7914) of the phrase's 16 bytes, salt PHRASE_SALT, cost SCRYPT. Derived when needed, never
    stored or cached."""
    _check_entropy(entropy)
    return Scrypt(salt=PHRASE_SALT, length=32, **SCRYPT).derive(bytes(entropy))


def _is_count(x):
    return type(x) is int and x >= 0   # (not a bool, not a float)


def _check_writer(writer):
    return isinstance(writer, str) and 0 < len(writer) <= 64


def seal_envelope(entropy, keys, writer, updated):
    """The key envelope: the data keys (1 to MOST_KEYS different 32-byte keys, in order), the writing install's id
    (writer, 1-64 characters) and when it wrote (updated, epoch seconds), as JSON sealed SGE1 under phrase_key(entropy).
    ValueError, with a fixed message, for anything else."""
    _check_entropy(entropy)
    if not isinstance(keys, (list, tuple)) or not 1 <= len(keys) <= MOST_KEYS:
        raise ValueError("A key envelope holds 1 to 64 keys.") from None
    if not all(isinstance(k, (bytes, bytearray)) and len(k) == 32 for k in keys):
        raise ValueError("Each key in a key envelope is 32 bytes.") from None
    if len({bytes(k) for k in keys}) != len(keys):
        raise ValueError("A key envelope holds each key once.") from None
    if not _check_writer(writer):
        raise ValueError("A key envelope's writer is 1 to 64 characters.") from None
    if not _is_count(updated):
        raise ValueError("A key envelope's time is a whole number of seconds, 0 or more.") from None
    body = json.dumps({"format": ENVELOPE_FORMAT, "keys": [base64.b64encode(bytes(k)).decode("ascii") for k in keys],
                       "updated": updated, "writer": writer}, separators=(",", ":"), sort_keys=True).encode()
    return crypto.seal(body, key=phrase_key(entropy))


def _unique(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a field twice")
    return out


def _no_constant(_):
    raise ValueError("not a number JSON allows")


def _key_of(text):
    """32 bytes from standard base64 written exactly as seal_envelope writes it; ValueError otherwise."""
    if not isinstance(text, str):
        raise ValueError("not a key")
    key = base64.b64decode(text.encode("ascii"), validate=True)
    if len(key) != 32 or base64.b64encode(key).decode("ascii") != text:
        raise ValueError("not a key")
    return key


def open_envelope(blob, entropy):
    """{"format": 1, "keys": [bytes, ...], "writer": str, "updated": int} from a key envelope. WrongPhrase if it
    wasn't sealed under this phrase (known from its key id, before any decryption); Refused(ENVELOPE_DAMAGED) for
    anything that isn't a whole, unchanged envelope of exactly that shape. ValueError if entropy isn't 16 bytes.
    About 1 wrong phrase in 2^32 gives a K_phrase with the same 4-byte key id; GCM then refuses it, and that phrase is
    reported as ENVELOPE_DAMAGED, not WrongPhrase."""
    _check_entropy(entropy)
    if not isinstance(blob, (bytes, bytearray)) or not _SGE_LEAST <= len(blob) <= _ENVELOPE_MOST \
            or blob[:4] != crypto.MAGIC:
        raise Refused(Refused.ENVELOPE_DAMAGED) from None
    key = phrase_key(entropy)
    kid = crypto.key_id(key)
    if bytes(blob[4:_SGE_HEAD]) != kid:
        raise WrongPhrase() from None
    out = None   # every refusal below is raised after its except block (see the module's notes)
    try:
        body = crypto.unseal(bytes(blob), keys={kid: key})   # this key alone: never cached
        d = json.loads(body.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_no_constant)
        if not isinstance(d, dict) or set(d) != {"format", "keys", "updated", "writer"}:
            raise ValueError("fields")
        fmt, texts, updated, writer = d["format"], d["keys"], d["updated"], d["writer"]
        if type(fmt) is not int or fmt != ENVELOPE_FORMAT:
            raise ValueError("format")
        if not isinstance(texts, list) or not 1 <= len(texts) <= MOST_KEYS:
            raise ValueError("keys")
        keys = [_key_of(t) for t in texts]
        if len(set(keys)) != len(keys) or not _check_writer(writer) or not _is_count(updated):
            raise ValueError("shape")
        out = {"format": fmt, "keys": keys, "writer": writer, "updated": updated}
    except (crypto.KeyError_, ValueError, UnicodeDecodeError, binascii.Error, RecursionError):
        pass
    if out is None:
        raise Refused(Refused.ENVELOPE_DAMAGED) from None
    return out


def _envelope_number(name):
    m = ENVELOPE.fullmatch(name) if isinstance(name, str) else None   # fullmatch: no trailing newline slips by
    if m is None:
        return None
    return int(m.group(1) or 0)


def envelope_names(names):
    """The key envelopes' names among names, highest number first; the plain sanguity-keys.sge counts as 0."""
    found = {n: k for n in names if (k := _envelope_number(n)) is not None}
    return sorted(found, key=found.get, reverse=True)


def next_envelope_name(names):
    """The name for a new envelope when old ones can't be overwritten (object lock): one above the highest among
    names, or sanguity-keys-1.sge. ValueError if that number wouldn't fit ENVELOPE (it would never be found again)."""
    top = max((k for n in names if (k := _envelope_number(n)) is not None), default=0)
    name = f"sanguity-keys-{top + 1}.sge"
    if not ENVELOPE.fullmatch(name):
        raise ValueError("No key envelope number is left at this target.") from None
    return name


def other_writer(envelope, uid, now):
    """True while another install's envelope holds its lease: written by a writer other than uid less than LEASE
    seconds before now. An envelope dated after now counts too, so a skewed clock never permits deletes.
    envelope: open_envelope's checked output (writer a str, updated an int that isn't a bool), never raw JSON."""
    return envelope["writer"] != uid and now - envelope["updated"] < LEASE


# ---------------------------------------------------------------- which data keys are kept

KEYS_META = "offsite.keys"   # meta: older data keys a copy still needs, as crypto.enc of a JSON list of base64
KEYS_UNREADABLE = "The older keys kept for off-site copies can't be read."
SECRET_META = "offsite.secret"   # meta, sealed: the storage's sign-in ({access_key_id, secret}, {password} or {private_key})
RECOVERY_META = "offsite.recovery"   # meta, sealed: the recovery phrase's 16 bytes, while escrow is on
HOSTKEY_META = "offsite.hostkey"   # meta, sealed: the SFTP server's pinned key (not secret: sealed so it can't be changed by hand)
UID_META = "offsite.uid"   # meta, plain: this install's random id, the key envelope's writer (made by slice 3)
ENV_META = "offsite.envelopes"   # meta, plain: the key envelopes this install left at a place, by name (offsite_jobs)
LOCK_META = "offsite.lockMost"   # meta, plain: {"days", "until"}, the longest lock a copy was sent under (slice 4)
SEALED_META = (SECRET_META, RECOVERY_META, KEYS_META, HOSTKEY_META)   # atrest.seal_everything reseals them
SIGN_IN = re.compile(r"[!-~]{1,256}")   # an access key id or a secret key: printable ASCII, no space, 1 to 256
PASSWORD_MOST = 512
BAD_SIGN_IN = "An access key id and a secret key are each 1 to 256 letters, digits and signs, without spaces."
BAD_PASSWORD = "The password must be one line of 1 to 512 characters."
_UID = re.compile(r"[0-9a-f]{32}")


def _password_ok(value):
    return (isinstance(value, str) and 1 <= len(value) <= PASSWORD_MOST
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _sealed_meta(db, name, refusal):
    """crypto.dec of a sealed meta value (None: not set). Refused(refusal) for one that isn't crypto.enc's, or doesn't
    open with the key file (another key's, damaged): a value not sealed is never taken as it is."""
    from . import db as dbm
    value = dbm.meta_get(db, name)
    if value is None:
        return None
    text = None   # the refusal is raised after the except block (see the module's notes)
    if isinstance(value, str) and value.startswith(crypto.FIELD):
        try:
            text = crypto.dec(value)
        except (crypto.KeyError_, ValueError):   # (binascii.Error and UnicodeDecodeError are ValueErrors)
            text = None
    if text is None:
        raise Refused(refusal) from None
    return text


def storage_secret(db):
    """The storage's sign-in, {"access_key_id", "secret"} (S3) or {"password"} (WebDAV/SFTP), from meta offsite.secret,
    or None while none is set. Refused(SECRET_UNREADABLE) when it can't be read, never with the value or what failed."""
    text = _sealed_meta(db, SECRET_META, Refused.SECRET_UNREADABLE)
    if text is None:
        return None
    got = None
    try:
        got = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        got = None
    ok_s3 = (isinstance(got, dict) and set(got) == {"access_key_id", "secret"}
             and all(isinstance(v, str) and SIGN_IN.fullmatch(v) for v in got.values()))
    ok_pw = isinstance(got, dict) and set(got) == {"password"} and _password_ok(got["password"])
    if not (ok_s3 or ok_pw):
        raise Refused(Refused.SECRET_UNREADABLE) from None
    return got


def set_storage_secret(db, value):
    """Keep the storage's sign-in ({"access_key_id": str, "secret": str} or {"password": str}) sealed in meta
    offsite.secret; None deletes it. ValueError (never the value) for anything else."""
    from . import db as dbm
    if value is None:
        dbm.meta_set(db, SECRET_META, None)
        return
    if isinstance(value, dict) and set(value) == {"password"}:
        if not _password_ok(value["password"]):
            raise ValueError(BAD_PASSWORD) from None
        dbm.meta_set(db, SECRET_META, crypto.enc(json.dumps(value, sort_keys=True, separators=(",", ":"))))
        return
    if not (isinstance(value, dict) and set(value) == {"access_key_id", "secret"}
            and all(isinstance(v, str) and SIGN_IN.fullmatch(v) for v in value.values())):
        raise ValueError(BAD_SIGN_IN) from None
    dbm.meta_set(db, SECRET_META, crypto.enc(json.dumps(value, sort_keys=True, separators=(",", ":"))))


def recovery_entropy(db):
    """The recovery phrase's 16 bytes, from meta offsite.recovery, or None while none is kept (escrow off, or no phrase
    made yet). Refused(PHRASE_UNREADABLE) when they can't be read."""
    text = _sealed_meta(db, RECOVERY_META, Refused.PHRASE_UNREADABLE)
    if text is None:
        return None
    entropy = None
    try:
        entropy = base64.b64decode(text.encode("ascii"), validate=True)
    except (ValueError, binascii.Error):   # (UnicodeEncodeError is a ValueError)
        entropy = None
    if entropy is None or len(entropy) != PHRASE_BYTES:
        raise Refused(Refused.PHRASE_UNREADABLE) from None
    return entropy


def set_recovery_entropy(db, entropy):
    """Keep the recovery phrase's 16 bytes sealed in meta offsite.recovery; None deletes them. ValueError for anything
    but 16 bytes."""
    from . import db as dbm
    if entropy is None:
        dbm.meta_set(db, RECOVERY_META, None)
        return
    _check_entropy(entropy)
    dbm.meta_set(db, RECOVERY_META, crypto.enc(base64.b64encode(bytes(entropy)).decode("ascii")))


def install_uid(db):
    """This install's id, the key envelope's writer: 32 random lower-case hex in meta offsite.uid (plain: it names no
    one and opens nothing), made the first time it's asked for, and made again if what's there isn't one."""
    from . import db as dbm
    uid = dbm.meta_get(db, UID_META)
    if isinstance(uid, str) and _UID.fullmatch(uid):
        return uid
    uid = secrets.token_hex(16)
    dbm.meta_set(db, UID_META, uid)
    return uid


LOCK_MOST = 365   # days: the longest lock the settings allow (offsite.lockDays)


def lock_most(db):
    """The lock high-water mark, {"days", "until"}: the most days a copy was locked for, and when the last of those
    locks ends (epoch seconds), so lowering "Lock each copy for" never lets a copy still locked be chosen for deleting.
    {"days": 0, "until": 0} while none was noted; None when what's kept isn't one (the caller then protects as if every
    copy were locked for LOCK_MOST days)."""
    from . import db as dbm
    value = dbm.meta_get(db, LOCK_META)
    if value is None:
        return {"days": 0, "until": 0}
    got = None
    try:
        got = json.loads(value, object_pairs_hook=_unique, parse_constant=_no_constant) if isinstance(value, str) else None
    except (ValueError, RecursionError):
        got = None
    if not (isinstance(got, dict) and set(got) == {"days", "until"} and _is_count(got["days"]) and _is_count(got["until"])
            and got["days"] <= LOCK_MOST):
        return None
    return got


def lock_days_at(mark, now):
    """The days a mark (lock_most's) still protects by at now: its days until its last lock ends, then 0; LOCK_MOST
    for an unreadable one."""
    if mark is None:
        return LOCK_MOST
    return mark["days"] if mark["until"] > now else 0


def note_lock(db, days, until, now):
    """Note an object sent locked for days, until until (epoch seconds): until becomes the later of the two, and days
    the larger of the mark's own (while its last lock holds) and these. An unreadable mark counts as LOCK_MOST days
    for LOCK_MOST from now, so noting never shortens what it protects."""
    from . import db as dbm
    if not (_is_count(days) and _is_count(until) and _is_count(now)) or not days:
        return
    mark = lock_most(db)
    if mark is None:
        mark = {"days": LOCK_MOST, "until": now + LOCK_MOST * 86400}
    out = {"days": max(lock_days_at(mark, now), min(days, LOCK_MOST)), "until": max(mark["until"], until)}
    dbm.meta_set(db, LOCK_META, json.dumps(out, sort_keys=True, separators=(",", ":")))


def _check_needed(needed):
    if not isinstance(needed, (set, frozenset)):   # (a str would match an id by substring)
        raise TypeError("The ids needed are a set.") from None


def envelope_keys(current, remembered, needed):
    """(keys, missing) for the key envelope. keys: every key in current (keyring order, the current key first), then
    each key in remembered not already listed whose outer key id is in needed, in remembered order; never a key twice.
    missing: the ids in needed that none of those keys gives (the caller warns). ValueError for a key that isn't 32
    bytes, without the key in the message."""
    _check_needed(needed)
    keys, ids = [], set()
    for k in current:
        k = bytes(k) if isinstance(k, (bytes, bytearray)) else k
        kid = outer_key_id(k)
        if k not in keys:
            keys.append(k)
            ids.add(kid)
    for k in remembered:
        k = bytes(k) if isinstance(k, (bytes, bytearray)) else k
        kid = outer_key_id(k)
        if kid in needed and k not in keys:
            keys.append(k)
            ids.add(kid)
    return keys, set(needed) - ids


def _remembered(value):
    """The keys meta offsite.keys holds (None: none). crypto.KeyError_ for anything but crypto.enc of a JSON list of
    32-byte keys in standard base64: a value not sealed is never taken as keys (crypto.dec would pass it through)."""
    if value is None:
        return []
    if not isinstance(value, str) or not value.startswith(crypto.FIELD):
        raise crypto.KeyError_(KEYS_UNREADABLE) from None
    keys = None   # the refusal is raised after the except block (see the module's notes)
    try:
        text = crypto.dec(value)   # crypto.KeyError_ (a missing key, a failed check) propagates as itself
        texts = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
        if not isinstance(texts, list):
            raise ValueError("not a list")
        keys = [_key_of(t) for t in texts]
    except (ValueError, binascii.Error, RecursionError):   # (crypto.KeyError_ isn't one: it propagates)
        pass
    if keys is None:
        raise crypto.KeyError_(KEYS_UNREADABLE) from None
    return keys


def remember_keys(db, needed):
    """Keep in meta offsite.keys every data key other than the current one, from the key file or already kept, whose
    outer key id is in needed (the ids of copies still stored), newest first: keyring order, then the kept order. So
    a copy stays openable after the admin deletes its key's old line. Sealed with crypto.enc under the current key;
    written only when the list changed or was sealed under another key (a rotation: otherwise deleting that key's
    line would make the list unreadable), and deleted when it is empty. Returns the list; logs nothing.
    crypto.KeyError_ if the kept list or the key file can't be read, and then the meta is left as it was: losing a
    kept key would make older copies unrecoverable."""
    from . import db as dbm
    _check_needed(needed)
    stored = dbm.meta_get(db, KEYS_META)
    old = _remembered(stored)
    current, ring = crypto.keyring.load()
    keep = []
    for k in itertools.chain(ring.values(), old):
        if k != current and k not in keep and outer_key_id(k) in needed:
            keep.append(k)
    stale = stored is not None and base64.b64decode(stored[len(crypto.FIELD):])[:4] != crypto.key_id(current)
    if keep != old or (stored is not None and (not keep or stale)):
        dbm.meta_set(db, KEYS_META, crypto.enc(json.dumps([base64.b64encode(k).decode("ascii") for k in keep]))
                     if keep else None)
    return keep


def keep(names, today=None, daily=7, weekly=4, monthly=12, protect=()):
    """The names of copies to keep, grandfather-father-son, by each backup's own time (its name's stamp). Pure, and it
    errs toward keeping: names are backup names (backup.NAME), and any other raises ValueError, so a stray object can
    never fall into "delete the rest". Kept: every copy dated after today (a clock that ran ahead), the newest one
    on or before today, every name in protect that is in names, the newest of each of the last `daily` days, of each
    of the last `weekly` ISO weeks (Monday to Sunday) and of each of the last `monthly` calendar months, today's
    day, week and month counting as the first. today defaults to clock.today().
    Stamps are local wall time: in the repeated hour when clocks go back, "newest" goes by the stamp, and copies that
    look dated in the future are kept."""
    for n in (daily, weekly, monthly):
        if type(n) is not int or n < 0:
            raise ValueError("A retention count must be a whole number, 0 or more.")
    if isinstance(protect, (str, bytes)):
        raise ValueError("protect must be a collection of names, not one string.")
    today = clock.today() if today is None else today
    stamped = {}
    for name in names:
        if not _match(_BACKUP, name):
            raise ValueError("Not a backup name.")
        stamp = _STAMP.match(name).group(1)
        day = None
        try:
            day = datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").date()
        except ValueError:
            pass
        if day is None:
            raise ValueError("Not a backup name.") from None
        stamped[name] = (stamp, day)
    kept = {n for n, (_, d) in stamped.items() if d > today}
    kept |= {n for n in protect if n in stamped}
    past = {n: v for n, v in stamped.items() if v[1] <= today}

    def newest(lo, hi):   # the newest copy dated lo <= day < hi
        found = [(v[0], n) for n, v in past.items() if lo <= v[1] < hi]
        return {max(found)[1]} if found else set()

    one = datetime.timedelta(days=1)
    if past:
        kept.add(max((v[0], n) for n, v in past.items())[1])
    for i in range(daily):
        d = today - i * one
        kept |= newest(d, d + one)
    monday = today - datetime.timedelta(days=today.weekday())
    for i in range(weekly):
        d = monday - datetime.timedelta(days=7 * i)
        kept |= newest(d, d + datetime.timedelta(days=7))
    for i in range(monthly):
        y, mo = divmod(today.year * 12 + today.month - 1 - i, 12)
        lo = datetime.date(y, mo + 1, 1)
        kept |= newest(lo, datetime.date(y + (mo == 11), (mo + 1) % 12 + 1, 1))
    return kept
