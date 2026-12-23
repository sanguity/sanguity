"""The phone app's backup: everything on the phone in one encrypted file, which ten recovery words open again. In phone
mode only (phone.py); routes_phone.py answers with what's here.

The file, in this order:
  a sealed archive    offsite.seal_file's output for backup.create's archive, as an off-site copy is
  the key envelope    offsite.seal_envelope's bytes: the keys to the records, sealed under the recovery phrase
  its length          4 bytes, big-endian
  MAGIC               last, so a file cut short has none
So the words open the envelope, its keys the archive, and the same keys the records inside.

The recovery phrase: made once and kept (sealed, offsite.RECOVERY_META) once two of its words are typed back. Until then
it's in memory only, and a stop forgets it. One kept that can't be read counts as none, so another can be made; files
made before still open with the first one's words.

A backup is made in FOLDER of the temporary folder, one at a time, read back whole, and only then given its name. It waits
there until the app says whether the person saved it (done), and is deleted either way. Only then is SAVED_META written:
a backup is never called saved on a guess. The next backup clears FOLDER first, whatever a stop left there.

Nothing here logs or answers a word, a key, a name or a path, but for the words themselves in make_phrase and phrase.
"""
import contextlib, datetime, errno, hashlib, json, logging, os, shutil, sqlite3, tempfile, threading

from . import backup, clock, config, crypto, db as dbm, offsite, uploads

MAGIC = b"SGPHONE1"
TAIL = 4 + len(MAGIC)   # bytes after the key envelope: its length, then MAGIC
FOLDER = "backup"
SAVED_META = "phone.backup"   # meta, plain: {"at": seconds, "revs": {profile id: records_rev}} as the last saved copy was taken
ASK_DAYS = 30   # how old the last saved backup is before new records ask for another
WRONG_WORDS_SAID = "Those aren't the two words. Look at what you wrote down and try again."
NEED_PHRASE_SAID = "Make your recovery phrase first."
KEPT_SAID = "You already have a recovery phrase."
BUSY_SAID = "A backup is already being made."
NO_ROOM_SAID = "There isn't enough space on this phone. This needs about {need} free, and there's {free}."
FULL_SAID = "There isn't enough space on this phone. Free some space and try again."
NOT_WHOLE_SAID = "The backup didn't come out right, so it wasn't saved. Try again."
log = logging.getLogger("sanguity")

_lock = threading.Lock()   # held to read or change the two below, and what's saved because of them
_waiting = None   # the phrase shown but not confirmed: {"entropy", "words", "positions"}
_offered = None   # the finished file the app was told of: {"name", "at", "revs"}
_making = threading.Lock()   # held while a backup is made


class Refused(Exception):
    """What was asked can't be done: said, in words for the person, and the answer's status."""
    def __init__(self, status, said):
        super().__init__(said)
        self.status, self.said = status, said


class NoRoom(Refused):
    """Too little space: need and free in bytes, None for one that isn't known. They're said only where they show it: a
    phone that filled up can have room again by the time it's looked at."""
    def __init__(self, need, free):
        said = FULL_SAID
        if need is not None and free is not None and free < need and uploads._size(free) != uploads._size(need):
            said = NO_ROOM_SAID.format(need=uploads._size(need), free=uploads._size(free))
        super().__init__(507, said)


# ---------------------------------------------------------------- the recovery phrase

def _kept(db):
    """The kept phrase's 16 bytes, None with none, or with one that can't be read."""
    try:
        return offsite.recovery_entropy(db)
    except offsite.Refused:
        return None


def make_phrase(db):
    """A new phrase's words and the two positions to type back, in place of one not confirmed yet."""
    global _waiting
    with _lock:
        if _kept(db) is not None:
            raise Refused(409, KEPT_SAID)
        entropy, words = offsite.new_phrase()
        _waiting = {"entropy": entropy, "words": words, "positions": offsite.positions()}
        return {"words": words, "positions": list(_waiting["positions"])}


def _same(typed, word):
    return isinstance(typed, str) and typed.strip().casefold() == word


def confirm_phrase(db, w1, w2):
    """Keep the phrase waiting, if these are the words at its two positions, in that order."""
    global _waiting
    with _lock:
        if _kept(db) is not None:
            raise Refused(409, KEPT_SAID)
        if _waiting is None:   # the app was ended since
            raise Refused(409, NEED_PHRASE_SAID)
        if not all(_same(typed, _waiting["words"][n - 1]) for typed, n in zip((w1, w2), _waiting["positions"])):
            raise Refused(400, WRONG_WORDS_SAID)
        with dbm.transaction(db):
            offsite.set_recovery_entropy(db, _waiting["entropy"])
        _waiting = None
        return {"ok": True}


def phrase(db):
    entropy = _kept(db)
    if entropy is None:
        raise Refused(404, NEED_PHRASE_SAID)
    return {"words": offsite.words_of(entropy)}


# ---------------------------------------------------------------- when to ask for one

def _revs(db):
    return {str(r["id"]): r["records_rev"] for r in db.execute("SELECT id, records_rev FROM profiles")}


def _saved(db):
    """SAVED_META's value, None with no backup saved."""
    v = dbm.meta_get(db, SAVED_META)
    return json.loads(v) if v else None


def status(db):
    """Whether a phrase is kept, the day the last saved backup was made, and whether to ask for one: with records and none
    saved, or with new ones since and the last one ASK_DAYS old. One dated as far ahead was made while the phone's clock
    was wrong, and counts as that old."""
    saved, revs = _saved(db), _revs(db)
    if saved is None:
        ask = any(revs.values())
    else:
        ask = (abs(clock.now().timestamp() - saved["at"]) >= ASK_DAYS * 86400
               and any(rev != saved["revs"].get(pid, 0) for pid, rev in revs.items()))
    day = saved and datetime.datetime.fromtimestamp(saved["at"]).date().isoformat()
    return {"phrase": _kept(db) is not None, "saved": day, "ask": ask}


# ---------------------------------------------------------------- the file

def _folder():
    return os.path.join(tempfile.gettempdir(), FOLDER)


def _clear():
    with contextlib.suppress(FileNotFoundError):   # no temporary folder can be written to
        shutil.rmtree(_folder(), ignore_errors=True)


def _needed():
    """The room a backup needs: twice the database and files, as the archive and its sealed copy are both there once."""
    paths = [config.DB_PATH, config.DB_PATH + "-wal", *backup._data_files().values(),
             *(p for _, p in backup._watch_files())]
    return 2 * sum(backup._size(p) for p in paths)


def _free():
    try:
        folder = tempfile.gettempdir()
    except FileNotFoundError:   # none can be written to, as on a full phone: the records' own folder says whether it is
        folder = config.DATA_DIR
    return shutil.disk_usage(folder).free


def _is_full(e):
    """Whether e says the disk is full, from a file or from SQLite."""
    return (isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)
            or isinstance(e, sqlite3.Error) and (getattr(e, "sqlite_errorcode", None) or 0) & 0xff == sqlite3.SQLITE_FULL)


def _why(e, need):
    """The refusal for e, which stopped a backup, asked while what it made is still there: once that's cleared, the free
    space says nothing of why."""
    if _is_full(e):
        free = None
        with contextlib.suppress(OSError):
            free = _free()
        return NoRoom(need, free)
    log.error("the phone's backup failed: %s", type(e).__name__)   # its words may hold a path
    return Refused(500, NOT_WHOLE_SAID)


class _First:
    """The first size bytes of the open file f, as a file to read: the sealed archive, without what follows it."""
    def __init__(self, f, size):
        self.f, self.left = f, size
        f.seek(0)

    def read(self, n):
        piece = self.f.read(min(n, self.left))
        self.left -= len(piece)
        return piece


def _opens_to(path, entropy, sha256):
    """Whether the file at path, opened as a restore would with only the phrase, holds the archive with this SHA-256.
    Nothing is written. Anything damaged raises instead."""
    with open(path, "rb") as f:
        end = f.seek(-TAIL, os.SEEK_END)
        length, magic = int.from_bytes(f.read(4), "big"), f.read()
        if magic != MAGIC:
            return False
        f.seek(end - length)
        outer = [offsite.outer_key(k) for k in offsite.open_envelope(f.read(length), entropy)["keys"]]
        h = hashlib.sha256()
        for piece in crypto._stream_chunks(_First(f, end - length), {crypto.key_id(k): k for k in outer}):
            h.update(piece)
    return h.hexdigest() == sha256


def _write(db, entropy, at, name):
    """The backup made at FOLDER/name, whole and read back, with nothing else left there; the profiles' revs, read before
    the copy is taken, so a change meanwhile counts as new."""
    folder = _folder()
    os.makedirs(folder, mode=0o700)   # one still there couldn't be cleared: an error
    with dbm.transaction(db):
        uid, revs = offsite.install_uid(db), _revs(db)
    archive, sealed = backup.create(dest=folder), os.path.join(folder, "sealed")
    sha256 = offsite.sha256_of(archive)
    current, keys = crypto.keyring.load()
    offsite.seal_file(archive, sealed, current)
    os.remove(archive)
    envelope = offsite.seal_envelope(entropy, [current, *(k for k in keys.values() if k != current)], uid, at)
    with open(sealed, "ab") as f:
        f.write(envelope + len(envelope).to_bytes(4, "big") + MAGIC)
        f.flush()
        if not _opens_to(sealed, entropy, sha256):
            raise ValueError("the finished file doesn't hold the archive")
        crypto.replace_synced(f, sealed, os.path.join(folder, name))
    return revs


def make(db):
    """Make a backup and offer it, in place of one offered before. Whatever stops it, nothing of it is left."""
    global _offered
    entropy = _kept(db)
    if entropy is None:
        raise Refused(409, NEED_PHRASE_SAID)
    if not _making.acquire(blocking=False):
        raise Refused(409, BUSY_SAID)
    try:
        with _lock:   # done() clears the folder only while one is offered, so never under this one
            _offered = None
        need, now, whole = None, clock.now(), False
        at, name = int(now.timestamp()), f"Sanguity-backup-{now:%Y-%m-%d}.sanguity"
        try:
            _clear()
            need, free = _needed(), _free()
            if free < need:
                raise NoRoom(need, free)
            revs = _write(db, entropy, at, name)
            whole = True
        except (OSError, sqlite3.Error, ValueError, MemoryError, backup.BackupError, crypto.KeyError_, offsite.Refused) as e:
            raise _why(e, need) from None
        finally:
            if not whole:
                _clear()
        with _lock:
            _offered = {"name": name, "at": at, "revs": revs}
        return {"name": name}
    finally:
        _making.release()


def done(db, name, saved):
    """The app is finished with the file called name: it's deleted, then, if the person saved it, noted as the last saved
    backup. In that order: a stop between forgets a saved one, which only asks again, and a full phone has room for the
    note. Said of any other file, such as one a stop left, it changes nothing."""
    global _offered
    with _lock:
        if _offered is not None and name == _offered["name"]:
            _clear()
            if saved is True:
                with dbm.transaction(db):
                    dbm.meta_set(db, SAVED_META, json.dumps({"at": _offered["at"], "revs": _offered["revs"]}))
            _offered = None   # last: the app can say so again if the note failed
    return status(db)
