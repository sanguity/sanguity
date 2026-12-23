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

A restore (restore, then before_start, both with the engine stopped) never changes the data in use: it leaves the old data
or the new, whole, whenever the phone stops it. Where the file's keys open the person's own records here, only the key was
lost: those stay, as they may be newer than the backup, and nothing is unpacked. Beside the data folder, on
the same file system:
  RESTORING   the backup, unpacked, checked and made ready to open. READY is written in it last, with the id of its first
              key: without that it's half made, and cleared
  REPLACED    the data that was here, moved aside as the restored one takes its place, until that has opened
  DISCARDED   whatever is being deleted: renamed first, so nothing half deleted is ever taken for whole
In order: restore fills RESTORING and gives the app the backup's keys; the app keeps them in the phone's secure storage;
before_start, given them, renames the data folder to REPLACED and RESTORING to the data folder; the start opens it, and
opened deletes REPLACED. Stopped before the keys are kept, the old ones open the old data, and RESTORING is cleared.
Stopped after, the next before_start goes on from there. The data folder still holds READY until it has opened: a second
restore before that replaces it and leaves REPLACED, the person's own, as it is. Until then restored_waiting says so.

Nothing here logs or answers a word, a key, a name or a path, but for the words themselves in make_phrase and phrase.
"""
import contextlib, datetime, errno, hashlib, json, logging, os, shutil, sqlite3, sys, tarfile, tempfile, threading, zlib

from . import atrest, backup, clock, config, crypto, db as dbm, offsite, phone, profiles, uploads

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
INCOMING = "incoming.sanguity"   # in the temporary folder: the app's copy of the file to restore
RESTORING, REPLACED, DISCARDED = (config.DATA_DIR + end for end in (".restoring", ".replaced", ".discarded"))
READY = "ready.json"   # {"key": the id of the first key the restored data opens with, hex}
WRONG_PHRASE_SAID = "Those words don't open this backup. Check them against what you wrote down."
NOT_OURS_SAID = "This file isn't a Sanguity backup from a phone."
DAMAGED_SAID = ("This backup is damaged or isn't all there, so it can't be used. Nothing on this phone was changed. Try "
                "another copy of it.")
NEWER_SAID = "This backup was made by a newer version of Sanguity. Update the app, then try again."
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


class CannotRestore(Exception):
    """A file that can't be restored: said, in words for the person, and why: "words" (they don't open it), "file" (not a
    backup, or not a whole one) or "newer"."""
    def __init__(self, why, said):
        super().__init__(said)
        self.why, self.said = why, said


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
    """Whether e says the disk is full, from a file or from SQLite, which has another word for no room for a log's index."""
    code = (getattr(e, "sqlite_errorcode", None) or 0) if isinstance(e, sqlite3.Error) else 0
    return (isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)
            or code & 0xff == sqlite3.SQLITE_FULL or code == sqlite3.SQLITE_IOERR_SHMSIZE)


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


def _open_file(f, entropy):
    """The open file f, whoever made it, opened with the phrase: (the key envelope, the archive's bytes, a piece at a time).
    Raises CannotRestore for one that isn't laid out as a backup or that the phrase doesn't open; a damaged archive raises
    as it's read."""
    head = f.read(19)
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - TAIL))
    tail, sealed = f.read(), head[:4] == crypto.STREAM
    if tail[-len(MAGIC):] != MAGIC:   # one that begins as a backup is cut short; an empty one is all a stopped save left
        raise CannotRestore("file", DAMAGED_SAID if sealed or not size else NOT_OURS_SAID)
    length = int.from_bytes(tail[:4], "big")
    end = size - TAIL - length
    # the size of a chunk is the file's own word, and so much is read at once
    if not sealed or length > offsite._ENVELOPE_MOST or end < 19 or int.from_bytes(head[15:], "big") != crypto.CHUNK:
        raise CannotRestore("file", DAMAGED_SAID)
    f.seek(end)
    try:
        envelope = offsite.open_envelope(f.read(length), entropy)
    except offsite.WrongPhrase:
        raise CannotRestore("words", WRONG_PHRASE_SAID) from None
    except offsite.Refused:
        raise CannotRestore("file", DAMAGED_SAID) from None
    outer = [offsite.outer_key(k) for k in envelope["keys"]]
    return envelope, crypto._stream_chunks(_First(f, end), {crypto.key_id(k): k for k in outer})


def _opens_to(path, entropy, sha256):
    """Whether the file at path, opened as a restore would with only the phrase, holds the archive with this SHA-256.
    Nothing is written. Anything damaged raises instead."""
    with open(path, "rb") as f:
        h = hashlib.sha256()
        for piece in _open_file(f, entropy)[1]:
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
        except (OSError, sqlite3.Error, ValueError, MemoryError, backup.BackupError, crypto.KeyError_, offsite.Refused,
                CannotRestore) as e:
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


# ---------------------------------------------------------------- restoring one

# what a file someone changed on purpose, or a damaged one, raises as it's read, unpacked and brought up to date
_BAD = (backup.BackupError, crypto.KeyError_, offsite.Refused, tarfile.TarError, zlib.error, EOFError, ValueError, TypeError,
        AttributeError, LookupError, ArithmeticError, RuntimeError, sqlite3.Error)
_BAD_NAME = (errno.ENOTDIR, errno.EEXIST, errno.EISDIR, errno.ENAMETOOLONG, errno.EINVAL, errno.EILSEQ)   # of a file in it
# SQLite's own, by primary code, that speak of the phone and not of the file
_PHONES = (sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_BUSY,
           sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_NOMEM)


def _why_not(e, outside):
    """The error for the app, for e, which stopped a restore: a new one, or one of this module's own, whose words are its.
    outside: the error the caller was handling as it asked for the restore, which Python puts behind e but isn't of it."""
    if isinstance(e, (CannotRestore, Refused)):
        e.__cause__ = e.__context__ = None
        return e
    why = [e]
    while (x := why[-1].__context__) is not None and x is not outside:   # SQLite undoes a write there's no room for
        why.append(x)                                                    # itself, so undoing it fails too
    if any(map(_is_full, why)):
        return NoRoom(None, None)
    log.error("the restore stopped: %s", type(e).__name__)   # its words may hold a path
    if isinstance(e, MemoryError):
        return OSError(errno.ENOMEM, os.strerror(errno.ENOMEM))
    if any(isinstance(x, sqlite3.Error) and (getattr(x, "sqlite_errorcode", None) or 0) & 0xff in _PHONES for x in why):
        return OSError(errno.EIO, os.strerror(errno.EIO))
    for x in why:   # backup.verify's own error may hide it; one with no errno is gzip's, of the file
        if isinstance(x, OSError) and x.errno is not None and x.errno not in _BAD_NAME:
            return OSError(x.errno, os.strerror(x.errno))
    return CannotRestore("file", DAMAGED_SAID)


def _discard(folder=None):
    """Delete folder, if it's there, and whatever a stop left of the last one. It's renamed first: a stop leaves it whole
    under its own name, or gone from there."""
    shutil.rmtree(DISCARDED, ignore_errors=True)
    if folder is not None and os.path.lexists(folder):
        _rename(folder, DISCARDED)
        shutil.rmtree(DISCARDED, ignore_errors=True)


def _rename(folder, to):
    """On disk before anything that counts on it is done."""
    os.rename(folder, to)
    crypto._sync_folder(to)


def _room(need, there=0):
    """Raises NoRoom without need bytes for a restore, of which there are in its folder already."""
    free = shutil.disk_usage(RESTORING).free + there
    if free < need:
        raise NoRoom(need, free)


def _from_newer(archive):
    """Whether the archive's manifest says that a later version made it, by a higher format or schema than this one's: asked
    before backup.verify, which would call whatever else is new in it damage. Nothing of the file is taken from this but the
    answer. A manifest that can't be read raises, as damage does."""
    with tarfile.open(archive, "r:gz") as tar:
        manifest = json.load(tar.extractfile("manifest.json"))
    return any(type(said) is int and said > ours for said, ours in ((manifest.get("format"), backup.FORMAT),
                                                                   (manifest.get("schema"), len(dbm.SCHEMA))))


def _unpack(pieces, size):
    """The archive in pieces, of a file of size bytes that the phrase opened, checked, and the records in it, and nothing else,
    written in RESTORING. The keys in use are the file's."""
    archive = os.path.join(RESTORING, "archive")
    _room(2 * size)   # the archive, and at least as much out of it
    with os.fdopen(os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        for piece in pieces:
            out.write(piece)
    if _from_newer(archive):
        raise CannotRestore("newer", NEWER_SAID)
    manifest = backup.verify(archive)
    if not backup.seal_state(manifest) or any(type(manifest.get(k)) is not int for k in ("format", "schema")):
        raise CannotRestore("file", DAMAGED_SAID)   # a phone's always has a seal
    with tarfile.open(archive, "r:gz") as tar:
        ours = [m for m in tar.getmembers() if m.name.split("/")[0] in ("sanguity.db", *backup.CONTENTS)]
        if any(m.name in backup.CONTENTS for m in ours):   # a file where a folder goes
            raise CannotRestore("file", DAMAGED_SAID)
        size = os.path.getsize(archive)
        # the database twice: bringing it up to date can write as much again
        _room(size + sum(m.size * (2 if m.name == "sanguity.db" else 1) for m in ours), size)
        for m in ours:
            backup._extract_checked(tar, m, os.path.join(RESTORING, *m.name.split("/")), manifest)
    os.remove(archive)


def _make_ready(entropy, at):
    """RESTORING's database, checked to be a phone's own and nothing more, made the one to open: brought up to date, with
    no sign-in, the phrase kept, and the backup itself as the last one saved."""
    path = os.path.join(RESTORING, "sanguity.db")
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        try:
            dbm._refuse_newer(db)
        except SystemExit:
            raise CannotRestore("newer", NEWER_SAID) from None
        backup._refuse_foreign(db, phone._version(db))   # before a step runs: a trigger added to it would run too
        dbm.upgrade(db)
        backup._refuse_foreign(db, len(dbm.SCHEMA))
        person = db.execute("SELECT 1 FROM users WHERE id=? AND NOT disabled AND NOT is_admin", (phone._person_id(db),)).fetchone()
        if phone._not_own(db) or not person or not backup._pepper(db, "main"):   # or one the engine wouldn't open
            raise CannotRestore("file", DAMAGED_SAID)
        try:
            profiles.check_folders(db, RESTORING)   # as each start does, which would stop there every time
        except SystemExit:
            raise CannotRestore("file", DAMAGED_SAID) from None
    backup._ready(path, None)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        with dbm.transaction(db):
            offsite.set_recovery_entropy(db, entropy)
            dbm.meta_set(db, SAVED_META, json.dumps({"at": at, "revs": _revs(db)}))


def _all_on_disk():
    """Every file and folder in RESTORING is on disk, not only on its way there. Raises OSError for a file that isn't."""
    def stop(e):
        raise e
    for top, _, names in os.walk(RESTORING, topdown=False, onerror=stop):
        for n in names:
            with open(os.path.join(top, n), "rb") as f:
                os.fsync(f.fileno())
        crypto._sync_folder(os.path.join(top, ""))
    crypto._sync_folder(RESTORING)
    if (whole_drive := getattr(crypto.fcntl, "F_FULLFSYNC", None)) is not None:   # an iPhone's fsync stops at the drive's cache
        with contextlib.suppress(OSError), open(os.path.join(RESTORING, "sanguity.db"), "rb") as f:
            crypto.fcntl.fcntl(f.fileno(), whole_drive)


def _write_ready(key):
    """RESTORING is whole: said in it, once everything else in it is on disk."""
    _all_on_disk()
    path = os.path.join(RESTORING, READY)
    with os.fdopen(os.open(path + ".part", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as f:
        json.dump({"key": crypto.key_id(key).hex()}, f)
        crypto.replace_synced(f, path + ".part", path)
    crypto._sync_folder(RESTORING)


# SQLite's own, in full, for data that can't be read now or later: bytes the phone can't read, and a journal beside it, which
# only a database stopped as it was first made has, before it holds anything. The others in _PHONES may pass
_UNREADABLE = (sqlite3.SQLITE_IOERR_READ, sqlite3.SQLITE_IOERR_SHORT_READ, sqlite3.SQLITE_IOERR_CORRUPTFS,
               sqlite3.SQLITE_READONLY_ROLLBACK)


def _keys_open(folder):
    """Whether the data in folder has a profile and the keys in use open it, asked as a start does (atrest.key_opens),
    writing nothing. Not whether a start on it would work: with the right key, damaged records are still the person's. False
    for data that can't be read; an error of the phone's that may pass is raised, as those records would be taken for
    lost."""
    path = os.path.join(folder, "sanguity.db")
    if not phone._size(path):   # opening an empty one would delete its log
        return False
    try:
        with phone._looked_at(path) as db:
            if not db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
                return False
            return atrest.key_opens(db) is not False
    except sqlite3.Error as e:
        code = getattr(e, "sqlite_errorcode", None) or 0
        if code & 0xff in _PHONES and code not in _UNREADABLE:
            raise
        return False


def _whose():
    """Where the person's own records are, or may be: the data folder, or REPLACED while the data folder has a restore that
    hasn't opened, or nothing of anyone's; None with none in either."""
    if not _unopened() and phone.may_hold():
        return config.DATA_DIR
    return REPLACED if os.path.lexists(REPLACED) else None


def _own_back():
    """REPLACED is the data folder again, in place of what's there. A stop between leaves no data folder, and the next
    before_start does the rest (_put_back)."""
    _discard(config.DATA_DIR)
    _rename(REPLACED, config.DATA_DIR)


@phone._no_path
def restore(path, words):
    """With the engine stopped: the backup file at path, the app's own copy, unpacked and checked in RESTORING with the words
    as they were typed: (keys, kept), its keys, the current one first, for the app to keep and give before_start. The data in
    use isn't touched.

    kept: only the key was lost. Those keys open the person's own records here, which may be newer than the backup, so nothing
    is unpacked, and before_start opens them as they are. Ones moved aside for another restore are the data folder again.

    A restore that waits is cleared once the words open this file, not before. The file is deleted at the end; whatever stops
    this leaves it, so other words can be tried, and nothing else. Raises CannotRestore, NoRoom, or OSError without a path in
    its words, nor in an error behind it."""
    outside, error = sys.exception(), None   # error: raised outside its except, so the one it's for isn't kept behind it
    try:
        entropy = offsite.entropy_of(words)
    except offsite.PhraseError as e:   # how many, or which one; else ten of its words that no phrase is made of
        said = str(e)
        error = CannotRestore("words", said if said.startswith(("A recovery", "Word ")) else WRONG_PHRASE_SAID)
    if error:
        raise error
    before, half = crypto.keyring._handed, False
    try:
        with open(path, "rb") as f:
            envelope, pieces = _open_file(f, entropy)
            if envelope["updated"] > offsite.CALENDAR_END:
                raise CannotRestore("file", DAMAGED_SAID)
            crypto.keyring.hand_over(envelope["keys"])
            own = _whose()
            kept = own is not None and _keys_open(own)
            _discard(RESTORING)   # when kept too: with the same first key, before_start would put it in place
            if not kept:
                half = True
                os.mkdir(RESTORING, 0o700)
                _unpack(pieces, os.path.getsize(path))
        if not kept:
            _make_ready(entropy, envelope["updated"])
            _write_ready(envelope["keys"][0])
            half = False
        elif own == REPLACED:
            _own_back()
    except (OSError, MemoryError, CannotRestore, Refused, *_BAD) as e:
        error = _why_not(e, outside)
    finally:
        crypto.keyring.hand_over(before)
        if half:
            with contextlib.suppress(OSError):   # half made: before_start clears it too
                _discard(RESTORING)
    if error:
        raise error
    with contextlib.suppress(OSError):   # it's done all the same, and before_start clears the file too
        phone._remove(path)
    return envelope["keys"], kept


def _key_of(folder):
    """The id of the key a whole restore in folder opens with, None with none there that hasn't opened yet."""
    try:
        with open(os.path.join(folder, READY), encoding="ascii") as f:
            return json.load(f)["key"]
    except (FileNotFoundError, NotADirectoryError, ValueError, TypeError, LookupError):
        return None


@phone._no_path
def restored_waiting():
    """Whether a restore is whole and its data hasn't opened yet: it waits for before_start, or is in place and no start on
    it has got as far as opened. While it's so the app makes no new key, and offers another backup if this one doesn't
    open. Still true if the phone stopped opened before its last step; the next start that works ends it."""
    return _key_of(RESTORING) is not None or _unopened()


def _unopened():
    """Whether the data folder is a backup's that hasn't opened yet."""
    return os.path.lexists(os.path.join(config.DATA_DIR, READY))


def _put_in_place():
    """RESTORING becomes the data folder. The person's own data stays, in REPLACED."""
    if os.path.lexists(config.DATA_DIR):
        if not os.path.lexists(REPLACED):
            _rename(config.DATA_DIR, REPLACED)
        elif _unopened() or not phone.may_hold():   # an earlier restore's, or the empty one the app makes as it opens
            _discard(config.DATA_DIR)
        else:   # never so by what's done here: neither is anyone's to delete
            raise OSError(errno.EEXIST, os.strerror(errno.EEXIST))
    _rename(RESTORING, config.DATA_DIR)


def _nobodys():
    """Whether the data folder has a database with no profile, that the keys handed over don't open, and no records."""
    if phone.may_hold() or not phone._size(config.DB_PATH):   # first: opening an empty one would delete its log
        return False
    with phone._opened("ro") as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            return False
        sealed = dbm.meta_get(db, "pepper")
    try:
        crypto.dec(sealed)
    except (crypto.KeyError_, ValueError):
        return True
    return False


def _clear_temporary():
    """What a stop left in the temporary folder: a backup half made, and the file to restore. By TMPDIR where it's set, as
    on a full phone Python finds no temporary folder it can use, and what's left there would keep it full."""
    folder = os.environ.get("TMPDIR")
    if not folder:
        with contextlib.suppress(FileNotFoundError):
            folder = tempfile.gettempdir()
    if folder:
        shutil.rmtree(os.path.join(folder, FOLDER), ignore_errors=True)
        with contextlib.suppress(OSError):
            os.remove(os.path.join(folder, INCOMING))


def _forget():
    """What this process still knows of the data it had open: other records can have the same profile ids and revisions."""
    global _waiting, _offered
    from . import look, records, settings
    with _lock:
        _waiting = _offered = None
    records.forget()
    look._cache.clear()
    settings._vw_kept.clear()


def _put_back(ids):
    """The person's own data, moved aside for a restore, is the data folder again if none of the keys, by their ids, is the
    restored data's: its key is gone, or never was kept. Nothing was ever added to that data, as it hasn't opened."""
    if os.path.lexists(REPLACED) and (_key_of(config.DATA_DIR) not in ids if _unopened() else not phone.may_hold()):
        _own_back()


@phone._no_path
def before_start(keys):
    """Before each start of the engine, with it stopped: the keys handed over; a restore that waits for the first of them put
    in place; and what a stop left cleared: a restore half made or for another key, a backup, the file to restore. A
    database the keys don't open is cleared too if it has no profile, as it's nobody's; never one that has, or may
    (phone.may_hold). Raises ValueError for keys that aren't, as Keyring.hand_over does, before anything is changed,
    and OSError."""
    crypto.keyring.hand_over(keys)
    ids = [crypto.key_id(k).hex() for k in keys]
    _forget()
    _clear_temporary()
    _discard()
    if _key_of(RESTORING) == ids[0]:
        _put_in_place()
    else:
        _discard(RESTORING)
        if _nobodys():
            _discard(config.DATA_DIR)
        _put_back(ids)
    os.makedirs(config.DATA_DIR, mode=0o700, exist_ok=True)


@phone._no_path
def opened():
    """phone.on_start's last step: the restored data has opened, so what it replaced goes, then the mark that it hasn't. Never
    without that mark: REPLACED may then be all there is of someone's records. Raises OSError, which stops the start, if
    either stays: records added from now on must never be taken for a restore that hasn't opened."""
    if _unopened():
        _discard(REPLACED)
        mark = os.path.join(config.DATA_DIR, READY)
        os.remove(mark)
        crypto._sync_folder(mark)   # else a power cut could bring it back; one that can't be synced stops nothing
