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

Names: a copy of sanguity-backup-YYYYMMDD-HHMMSS.tar.gz is stored as the same name plus ".sge"; check_name binds that
name to the backup's manifest, so a copy renamed or swapped at the provider is refused.

Unsealing fails closed: the plaintext goes to dest + ".part" (mode 600, made new), which becomes dest only after the
last chunk authenticates; on any failure nothing is left behind and Refused is raised.
"""
import datetime, hashlib, os, re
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
                try:
                    out.close()
                finally:
                    _remove(part)
                continue
            except BaseException:
                try:
                    out.close()
                finally:
                    _remove(part)
                raise
            try:
                crypto.replace_synced(out, part, dest)
            except BaseException:
                try:
                    out.close()
                finally:
                    _remove(part)
                raise
            return head[4:8].hex()
    raise Refused(Refused.DAMAGED) from None
