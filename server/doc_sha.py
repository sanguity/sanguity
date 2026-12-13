"""A document's keyed hash (schema step DOC-1, documents 2, #1400): documents.sha, so the same file added again is
found within its profile.

What is hashed is the document's bytes as stored (a stripped picture, a written PDF, a PDF as sent), their plaintext,
never the sealed file. The hash is an HMAC keyed from the pepper (atrest.load_pepper), as records.key_hash is: someone
holding only the database can't tell from it whether a file they have is there, and since the pepper never changes, a
rotation of the data key leaves every hash as it was. 32 hex characters, as key_hash.

Rows from before DOC-1 have NULL until worked out; the backfill, one row at a time in the text-recognition thread, is
documents 2's doc_sha.step. A file that can't be read gets "" (never picked again, never matched).
"""
import hashlib, hmac

from . import crypto

LABEL = b"sanguity document bytes\x00"


def secret(db):
    """The HMAC key: derived from the pepper, loaded when it isn't yet (as records._key_secret)."""
    from . import atrest, security as sec
    if sec._pepper is None:
        atrest.load_pepper(db)
    return hashlib.sha256(LABEL + sec._pepper).digest()


def of_bytes(db, data):
    """The keyed hash of data, 32 hex characters."""
    return hmac.new(secret(db), data, hashlib.sha256).hexdigest()[:32]


def of_file(db, path):
    """The keyed hash of a stored file's plaintext, read a piece at a time (crypto.iter_file: nothing is held whole, so
    no size cap); None when it can't be read (missing, unreadable, or sealed with a key this install doesn't have)."""
    h = hmac.new(secret(db), digestmod=hashlib.sha256)
    try:
        for piece in crypto.iter_file(path):
            h.update(piece)
    except (OSError, crypto.KeyError_, ValueError):
        return None
    return h.hexdigest()[:32]
