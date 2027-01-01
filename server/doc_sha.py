"""A document's keyed hash (schema step DOC-1, documents 2, #1400): documents.sha, so the same file added again is
found within its profile.

What is hashed is the document's bytes as stored (a stripped picture, a written PDF, a PDF as sent), their plaintext,
never the sealed file. The hash is an HMAC keyed from the pepper (atrest.load_pepper), as records.key_hash is: someone
holding only the database can't tell from it whether a file they have is there, and since the pepper never changes, a
rotation of the data key leaves every hash as it was. 32 hex characters, as key_hash.

Rows from before DOC-1 have NULL until worked out: step works out one, the newest first, on each turn of the
text-recognition thread (ocr._turn), a second apart while rows are left. That thread runs on every install, Tesseract
or not, so every install gets its hashes. A file that can't be read gets "" (never picked again, never matched).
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


def step(db):
    """Work out the hash of the newest document that has none yet ("" when its file can't be read). False when none
    is left. Only a row still NULL is written, so a hash set meanwhile (an Add) is never replaced."""
    from . import profiles
    r = db.execute("SELECT id, profile_id, path FROM documents WHERE sha IS NULL ORDER BY rowid DESC LIMIT 1").fetchone()
    if r is None:
        return False
    try:
        sha = of_file(db, profiles.document_path(db, r["profile_id"], r["path"]))
    except (crypto.KeyError_, ValueError):   # the path itself sealed with a key this install doesn't have, or damaged
        sha = None
    db.execute("UPDATE documents SET sha=? WHERE id=? AND sha IS NULL", ("" if sha is None else sha, r["id"]))
    if db.execute("SELECT 1 FROM edits WHERE profile_id=? AND action='merge' LIMIT 1", (r["profile_id"],)).fetchone():
        from . import records
        records._bump(db, r["profile_id"])   # whether a merge hides a document goes by these (edits.loses_file)
    return True
