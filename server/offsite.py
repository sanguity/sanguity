"""Off-site backups (#156): sealing a local backup again before it leaves this machine, and opening it back.

Slice 1 is library-only: plain functions with no routes, no network, no thread, no settings and no table. Nothing here
makes an outside request, imports a network module or server/net.py, logs, or prints. Every error message is a fixed
sentence, raised `from None`, and never holds a key, a key's hex or base64, or anything derived from one.

Formats: only crypto's existing ones, unchanged on disk, with a key of their own passed explicitly (never cached):
  copy   an SGS1 stream (see crypto) of the local backup's bytes, chunk size crypto.CHUNK, under K_out.
The local backup inside is an ordinary one: its fields and files are still sealed with the data key, as today.

Keys (derived when needed, never stored):
  K_out = HKDF-SHA256(data key, length 32, salt none, info b"sanguity offsite v1"), so the data key alone can't open a
          copy and a copy's key id (crypto.key_id(K_out)) says nothing about the data key's own id.
What is stored: nothing here. Data keys stay in the key file, as today.

Recovery phrase: 16 random bytes (128 bits) written as 10 words of EFF's large wordlist (server/wordlist/, CC BY 3.0),
a base-7776 number, most significant word first, as in diceware: an encoding, not cryptography. Ten words could hold
about 129.25 bits, so a 10-word value of 2^128 or more is refused as not a phrase, which catches many typos.
PhraseError names a word's position, never the word.

Names: a copy of sanguity-backup-YYYYMMDD-HHMMSS.tar.gz is stored as the same name plus ".sge"; check_name binds that
name to the backup's manifest, so a copy renamed or swapped at the provider is refused.

Unsealing fails closed: the plaintext goes to dest + ".part" (mode 600, made new), which becomes dest only after the
last chunk authenticates; on any failure nothing is left behind and Refused is raised.
"""
import contextlib, datetime, functools, hashlib, itertools, os, re, secrets
from collections import namedtuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import crypto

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

Sealed = namedtuple("Sealed", "size sha256 key_id")   # the sealed file's size, SHA-256 (hex), outer key id (8 hex)


class Refused(Exception):
    """An off-site copy that can't be opened, or isn't the backup its name says. The message is one of these."""
    NOT_SEALED = "This off-site copy isn't one Sanguity sealed."
    NO_KEY = "This off-site copy was sealed with a key this install doesn't have."
    DAMAGED = "This off-site copy failed its integrity check: it is damaged, cut short or was changed."
    OTHER_BACKUP = "This copy holds a different backup than its name says."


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
    try:
        got = datetime.datetime.fromisoformat(manifest["created"]).strftime("%Y%m%d-%H%M%S")
    except (KeyError, TypeError, ValueError, IndexError):
        raise Refused(Refused.OTHER_BACKUP) from None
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


# ---------------------------------------------------------------- the recovery phrase

class PhraseError(ValueError):
    """Words that aren't a recovery phrase. The message names a word's position, never the word."""


@functools.cache
def words():
    """The 7,776 recovery words, in the list's order (EFF's large wordlist, as published)."""
    try:
        with open(_WORDLIST, "rb") as f:
            text = f.read().decode("ascii")
    except (OSError, UnicodeDecodeError):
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
