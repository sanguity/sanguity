"""The phone app's backup: everything on the phone in one encrypted file, which opens on its own, or with a password if the
person set one. In phone mode only (phone.py); routes_phone.py answers with what's here.

The file, in this order:
  a sealed archive    offsite.seal_file's output for backup.create's archive, under a random key made for this file
  the keys' part      a byte for its kind, then: OPEN, the body; LOCKED, SALT random bytes and the body sealed (crypto.seal)
                      under Argon2id of the password with that salt, at ARGON2's costs, which are never read from a file
  its length          4 bytes, big-endian
  MAGIC               last, so a file cut short has none
The body is JSON: {"format": 1, "file": the file's own key, "keys": [the keys to the records, the current one first],
"updated": epoch seconds}, each key in base64. So the body's key opens the archive, and its keys the records inside. The
archive isn't sealed under one of the records' keys because every file holds those: an older file, with no password or
another one, would open each later file.

A file without a password is open to whoever has it, and nothing in it shows who made it.

The password: kept sealed (PASSWORD_META), in one form however a phone types it (_form), so it's never asked for to make a
backup. One that's kept but can't be read stops a backup: a file without one is never made in its place.

A backup is made in FOLDER of the temporary folder, one at a time, read back whole, and only then given its name. It waits
there until the app says whether the person saved it (done), and is deleted either way. Only then is SAVED_META written:
a backup is never called saved on a guess. The next backup clears FOLDER first, whatever a stop left there. None is made of
damaged records: the database is checked first, and what was packed by what a restore asks of it (_check).

Whether there's anything newer than the last one saved is told by a digest of every row (_held), kept with it, so a table
added later counts without being named here. NOT_COUNTED are the app's own notes, which opening and reading write. A start
may write the records another way (an update, a new folder): where nothing was newer before it, nothing is after
(start_begins, start_ends).

A restore (restore, then before_start, both with the engine stopped) never changes the data in use: it leaves the old data
or the new, whole, whenever the phone stops it. Where the file's keys open the person's own records here, only the key was
lost: those stay, as they may be newer than the backup, and nothing is unpacked. Unless the person chose that the backup
takes their place (replace): that's never decided here, not from damage either; look says whose records a backup has, for the app to ask with. Beside the data folder, on the same file
system:
  RESTORING   the backup, unpacked, checked and made ready to open. READY is written in it last, with the ids of its keys:
              without that it's half made, and cleared
  REPLACED    the data that was here, moved aside as the restored one takes its place, until that has opened
  DISCARDED   whatever is being deleted: renamed first, so nothing half deleted is ever taken for whole
In order: restore fills RESTORING and gives the app the backup's keys; the app keeps them in the phone's secure storage;
before_start, given them, renames the data folder to REPLACED and RESTORING to the data folder; the start opens it, and
opened deletes REPLACED. Stopped before the keys are kept, the old ones open the old data, and RESTORING is cleared.
Stopped after, the next before_start goes on from there. A backup in place of records with the same keys needs no new ones
kept, so it's settled once READY is written; and if it doesn't open, bringing a backup back without replace makes the old
data the data folder again, where its keys open that. The data folder still holds READY until it has opened: a second
restore before that replaces it and leaves REPLACED, the person's own, as it is. Until then restored_waiting says so.

Nothing here logs or answers a password, a key, a name or a path, but for the password itself in password.
"""
import base64, contextlib, datetime, errno, hashlib, itertools, json, logging, os, re, secrets, shutil, sqlite3, sys, tarfile
import tempfile, threading, unicodedata, zlib

from argon2 import exceptions as argon2_errors, low_level

from . import (accounts, atrest, backup, bidi, clock, config, crypto, db as dbm, offsite, phone, plainwords, profiles, route_policy,
               security, uploads, watch_keys)

MAGIC = b"SGPHONE2"   # its last character is the layout's version
TAIL = 4 + len(MAGIC)   # bytes after the keys' part: its length, then MAGIC
OPEN, LOCKED = b"\0", b"\1"   # the keys' part's kind: without a password, and with one
SALT = 16
ARGON2 = {"time_cost": 3, "memory_cost": 65536, "parallelism": 4, "hash_len": 32, "type": low_level.Type.ID, "version": 19}
KEYS_FORMAT = 1
KEYS_MOST = 1 << 13   # bytes: 64 keys come to about 3.2 KB, so a longer keys' part isn't one
PASSWORD_META = "phone.password"   # meta, sealed (atrest.seal_everything reseals it): the password for the next backups
PASSWORD_LEAST = 12   # characters; config.PASSWORD_MAX at most
FOLDER = "backup"
SAVED_META = "phone.saved"   # meta, plain: {"at": seconds, "revs": {profile id: records_rev}, "held": _held's, "lacks": _lacks_said's} as the last saved
                             # copy was taken
# tables whose changes are nothing new to back up: what was opened, read (a document's words are read again from it), signed in
# to, asked or run. An upload isn't a record
# until it's added, which writes rows in others, and each start clears away those that weren't
NOT_COUNTED = frozenset({
    "meta", "sqlite_sequence", "sqlite_stat1", "sqlite_stat4", "activity", "backup_runs", "connect_pending", "devices", "document_text", "jobs",
    "latest_seen", "news_seen", "notify_sent", "offsite_copies", "offsite_runs", "outside_contacts", "sessions", "signin_failures",
    "update_runs", "upload_files", "uploads"})
NEW_PROFILES = frozenset({"profiles", "memberships"})   # where one with nothing added to it has rows already
ROOM = 65536   # bytes a phone that isn't full has: twice what SQLite needs to read a database with a log (_no_room)
ASK_DAYS = 30   # how old the last saved backup is before new records ask for another
SHORT_SAID = "Use at least 12 characters. A few unrelated words are easy to remember."
LONG_SAID = "That password is too long."
COMMON_SAID = ("That password is on lists that people who break in try first. Pick another: a few unrelated words work "
               "well.")
UNREADABLE_SAID = ("The password kept on this phone can't be read, and backups need it. Turn it off, then add one "
                   "again.")
BUSY_SAID = "A backup is already being made."
NO_ROOM_SAID = "There isn't enough space on this phone. This needs about {need} free, and there's {free}."
FULL_SAID = "There isn't enough space on this phone. Free some space and try again."
LOOK_SAID = "There isn't enough space on this phone to show what was saved. Free some space, then look before saving again."   # (once.look)
NOT_WHOLE_SAID = "The backup didn't come out right, so it wasn't saved. Try again."
DAMAGED_HERE_SAID = "Some of the records on this phone are damaged, so a backup wasn't made."
INCOMING = "incoming.sanguity"   # in the temporary folder: the app's copy of the file to restore
LOOKING = "looking"   # and there too: what look() takes out of it, only while it asks
NAMED, NAME_MOST = 3, 60   # of whose records are in a backup: so many by name, at most so long
RESTORING, REPLACED, DISCARDED = (config.DATA_DIR + end for end in (".restoring", ".replaced", ".discarded"))
READY = "ready.json"   # {"keys": the ids of the keys the restored data opens with, the current one's first, hex}
NEEDS_SAID = "This backup has a password."
WRONG_SAID = "That password doesn't open this backup. Capital letters and spaces count."
TEST_SAID = "This backup is from an early test version of Sanguity, and can't be opened any more."
NOT_OURS_SAID = "This file isn't a Sanguity backup from a phone. If it holds health records, use Add records in Sanguity to add it."
DAMAGED_SAID = ("This backup is damaged or isn't all there, so it can't be used. Nothing on this phone was changed. Try "
                "another copy of it.")
NEWER_SAID = "This backup was made by a newer version of Sanguity. Update the app, then try again."
log = logging.getLogger("sanguity")

_lock = threading.Lock()   # held to read or change the one below, and what's saved because of it
_offered = None   # the finished file the app was told of: {"name", "at", "revs", "held"}
_nothing_newer = False   # whether this start began with nothing newer than the last saved backup
_making = threading.Lock()   # held while a backup is made, and while the password changes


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
    """A file that can't be restored: said, in words for the person, and why: "password" (it needs one, or another
    one), "file" (not a backup, or not a whole one) or "newer"."""
    def __init__(self, why, said):
        super().__init__(said)
        self.why, self.said = why, said


# ---------------------------------------------------------------- the password

def _form(text):
    """A password in the one form it's kept and tried in, as phones differ in how they type an accented letter, and add a
    space after a word. None for what can't be one: not text, or not writable as UTF-8."""
    return unicodedata.normalize("NFC", text).strip() if security.valid_utf8(text) else None


def _kept(db):
    """The password kept, None with none. Raises Refused for one that can't be read."""
    kept = unreadable = None
    try:
        kept = offsite._sealed_meta(db, PASSWORD_META, UNREADABLE_SAID)
    except offsite.Refused:
        unreadable = True
    if unreadable:
        raise Refused(409, UNREADABLE_SAID)
    return kept


def password(db):
    kept = _kept(db)
    if kept is None:
        raise Refused(404, route_policy.NOT_FOUND_SAID)
    return {"password": kept}


def _keep(db, text):
    """Keep this password, None for none, from the next backup on. One being made is waited for: it's without this one, and
    would hold it, sealed under keys that are in the same file."""
    with _making, dbm.transaction(db):
        dbm.meta_set(db, PASSWORD_META, None if text is None else crypto.enc(text))
    return status(db)


def set_password(db, text):
    text = _form(text)
    if text is None or len(text) < PASSWORD_LEAST:
        raise Refused(400, SHORT_SAID)
    if len(text) > config.PASSWORD_MAX:
        raise Refused(400, LONG_SAID)
    if any(v in security.BREACHED for v in security._variants(text)):
        raise Refused(400, COMMON_SAID)
    return _keep(db, text)


def drop_password(db):
    """No password from now on, whether or not the one kept can be read."""
    return _keep(db, None)


def _password_key(text, salt):
    """The key a password, in its one form, seals the keys' part with. MemoryError with too little memory for it."""
    key = None
    with contextlib.suppress(argon2_errors.HashingError):   # its costs are fixed, so nothing else is wrong
        key = low_level.hash_secret_raw(text.encode("utf-8"), salt, **ARGON2)
    if key is None:
        raise MemoryError
    return key


# ---------------------------------------------------------------- when to ask for one

def _revs(db):
    return {str(r["id"]): r["records_rev"] for r in db.execute("SELECT id, records_rev FROM profiles")}


def _counted(db):
    """{table: its columns} of the tables whose rows count as something to back up."""
    tables = [t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name") if t not in NOT_COUNTED]
    return {t: [r[1] for r in db.execute(f'PRAGMA table_info("{t}")')] for t in tables}


def _held(db):
    """{profile id: a digest of its rows in every table that counts, "": of the rows that are no profile's}."""
    digests, counted = {"": hashlib.sha256()}, _counted(db)
    was, db.text_factory = db.text_factory, bytes   # text no one can decode is for _check to refuse
    try:
        for table, columns in counted.items():
            key = "id" if table == "profiles" else "profile_id"
            at = columns.index(key) if key in columns else None
            for row in db.execute(f'SELECT * FROM "{table}"'):
                pid = "" if at is None or row[at] is None else str(row[at])
                digests.setdefault(pid, hashlib.sha256()).update(repr((table, tuple(row))).encode())
    finally:
        db.text_factory = was
    return {pid: h.hexdigest() for pid, h in digests.items()}


def _corrupt(e):
    """Whether e, SQLite's, says the database itself is damaged. Not on a full phone: that's said first, and damage once there's room."""
    return (getattr(e, "sqlite_errorcode", None) or 0) & 0xff in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) and not _is_full(e)


def _filled(db):
    """The ids of the profiles with anything added to them."""
    out = {pid for pid, rev in _revs(db).items() if rev}
    for table, columns in _counted(db).items():
        if "profile_id" in columns and table not in NEW_PROFILES:
            out.update(str(pid) for pid, in db.execute(f'SELECT DISTINCT profile_id FROM "{table}" WHERE profile_id IS NOT NULL'))
    return out


def _newer(db, saved):
    """Whether there's anything the backup that saved notes lacks. A profile deleted since isn't, nor a new one with nothing
    added to it. A note from before digests were kept has none, so whatever is there counts."""
    was, now = saved.get("held"), _held(db)
    if was is None:
        return bool(_filled(db))
    new = now.keys() - was.keys()
    return any(now[k] != was[k] for k in now.keys() & was.keys()) or bool(new and new & _filled(db))


def start_begins():
    """Before a start changes anything: whether there's nothing newer than the last saved backup, for start_ends."""
    global _nothing_newer
    _nothing_newer = False
    if not phone._size(config.DB_PATH) or not phone.may_clear():   # (a profile it lost would count as one removed)
        return
    with phone._opened("ro") as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            saved = _saved(db)
            _nothing_newer = saved is not None and "held" in saved and not _newer(db, saved)


def start_ends(db):
    """Once a start has made its own changes: with nothing newer before them, nothing is after, however they wrote it."""
    global _nothing_newer
    if _nothing_newer:
        _nothing_newer = False
        saved, held = _saved(db), _held(db)
        if held != saved["held"]:
            with dbm.transaction(db):
                dbm.meta_set(db, SAVED_META, json.dumps({**saved, "revs": _revs(db), "held": held}))


def _saved(db):
    """SAVED_META's value, None with no backup saved."""
    v = dbm.meta_get(db, SAVED_META)
    return json.loads(v) if v else None


def asks_from(db):
    """The moment (epoch seconds) from which a backup is asked for, now at the latest when it is already; None with nothing to
    ask for: with records and none saved, or with new ones since and the last one ASK_DAYS old. One dated as far ahead was
    made while the phone's clock was wrong, and counts as that old. The backup's reminder goes by it (phone_reminders.py)."""
    saved, now = _saved(db), clock.now().timestamp()
    if saved is None:
        return now if _filled(db) else None
    if not _newer(db, saved):
        return None
    return now if abs(now - saved["at"]) >= ASK_DAYS * 86400 else saved["at"] + ASK_DAYS * 86400


def status(db):
    """Whether a password is kept, readable or not; the day the last saved backup was made;
    whether to ask for a backup (asks_from); and what that last one lacks, as make said it, or None."""
    saved = _saved(db)
    try:
        # (one saved less than ASK_DAYS ago is asked for by nobody, without a look at every row)
        ask = (saved is None or abs(clock.now().timestamp() - saved["at"]) >= ASK_DAYS * 86400) and asks_from(db) is not None
    except sqlite3.DatabaseError as e:
        if not _corrupt(e):
            raise
        ask = True   # it can't be told, and making one says what's wrong
    day = saved and datetime.datetime.fromtimestamp(saved["at"]).date().isoformat()
    return {"password": dbm.meta_get(db, PASSWORD_META) is not None, "saved": day, "ask": ask, "lacks_said": saved and saved.get("lacks")}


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


class Room:
    """For one walk over what's damaged, whose errors can be very many: there, once one of them was asked about and there was room, so that no
    more is written for the others."""
    there = False


def _is_full(e, room=None):
    """Whether e says the disk is full, from a file or from SQLite, which has another word for no room for a log's index. Where
    SQLite can't make, lengthen or flush a file it needs, even only to read, it says that the disk or the database fails: then
    whether there's room is asked (_no_room), once for each error, whose answer stays though what was cleared since made some;
    and with room (Room), only till there is some."""
    if _says_full(e):
        return True
    code = getattr(e, "sqlite_errorcode", None) or 0
    # (with no code: Python's own, for text that isn't any, or this app's, for a database it couldn't use)
    if not config.PHONE or not (isinstance(e, sqlite3.Error) and code & 0xff in _MAYBE_FULL or type(e) in _NO_CODE and not code):
        return False
    if (full := getattr(e, "sanguity_full", None)) is None:
        full = e.sanguity_full = not (room and room.there) and _no_room()
    if room and not full:
        room.there = True
    return full


_MAYBE_FULL = (sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)   # primary codes
_NO_CODE = (sqlite3.DatabaseError, sqlite3.OperationalError)


def _says_full(e):
    """Whether e's own code is that of a full disk."""
    code = (getattr(e, "sqlite_errorcode", None) or 0) if isinstance(e, sqlite3.Error) else 0
    return (isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)
            or code & 0xff == sqlite3.SQLITE_FULL or code == sqlite3.SQLITE_IOERR_SHMSIZE)


_asking = threading.Lock()   # held while the file of _no_room is there


def _no_room():
    """Whether nothing can be written beside the records, asked by writing a small file of zeros there, which goes at once: what
    the system says is free can be megabytes when there's none. One a stop left goes at the next start (phone.copy_before_update).
    An error of another kind says nothing of the room, and hides none."""
    path, left = phone._room_path(), bytes(ROOM)
    if not os.path.isdir(config.DATA_DIR):   # a new phone's: a backup is brought back beside where they'll be
        path = os.path.join(RESTORING, os.path.basename(path))
    try:
        with _asking:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                try:
                    os.ftruncate(fd, ROOM)   # (as SQLite does, which can fail alone)
                    while left:
                        left = left[os.write(fd, left):]
                    os.fsync(fd)
                finally:
                    os.close(fd)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(path)
    except OSError as e:
        return _says_full(e)
    except MemoryError:
        return False
    return False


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


def _keys_part(file_key, keys, at, text):
    """The keys' part of a file whose archive is sealed for file_key, made at a time in epoch seconds: open, or under the
    password text."""
    def b64(key):
        return base64.b64encode(key).decode("ascii")
    body = json.dumps({"format": KEYS_FORMAT, "file": b64(file_key), "keys": [b64(k) for k in keys], "updated": at},
                      separators=(",", ":")).encode()
    if text is None:
        return OPEN + body
    salt = secrets.token_bytes(SALT)
    return LOCKED + salt + crypto.seal(body, key=_password_key(text, salt))


def _read_body(body):
    """{"file", "keys", "updated"} from the body of a keys' part, whoever wrote it; None for anything but exactly what
    _keys_part writes. No error leaves here: one could hold the keys."""
    with contextlib.suppress(ValueError, RecursionError):
        held = json.loads(body.decode("utf-8"), object_pairs_hook=offsite._unique, parse_constant=offsite._no_constant)
        if (isinstance(held, dict) and set(held) == {"format", "file", "keys", "updated"}
                and type(held["format"]) is int and held["format"] == KEYS_FORMAT and offsite._is_count(held["updated"])
                and isinstance(held["keys"], list) and 1 <= len(held["keys"]) <= offsite.MOST_KEYS):
            file_key, keys = offsite._key_of(held["file"]), [offsite._key_of(k) for k in held["keys"]]
            if len(set(keys)) == len(keys):
                return {"file": file_key, "keys": keys, "updated": held["updated"]}
    return None


def _open_part(part, typed):
    """(the body, the password that opened it, None for one that's open) of a keys' part. Raises CannotRestore."""
    kind, rest, text = part[:1], part[1:], None
    if kind == LOCKED:
        salt, sealed = rest[:SALT], rest[SALT:]
        if len(sealed) < offsite._SGE_LEAST or not crypto.encrypted(sealed):
            raise CannotRestore("file", DAMAGED_SAID)
        if typed is None or typed == "" or (text := _form(typed)) == "":
            raise CannotRestore("password", NEEDS_SAID)
        if text is None or not PASSWORD_LEAST <= len(text) <= config.PASSWORD_MAX:   # never one that was set
            raise CannotRestore("password", WRONG_SAID)
        key = _password_key(text, salt)
        if sealed[4:8] != crypto.key_id(key):
            raise CannotRestore("password", WRONG_SAID)
        rest = None
        with contextlib.suppress(crypto.KeyError_):
            rest = crypto.unseal(sealed, {crypto.key_id(key): key})
    elif kind != OPEN:
        rest = None
    held = None if rest is None else _read_body(rest)
    if held is None:
        raise CannotRestore("file", DAMAGED_SAID)
    return held, text


def is_one(f):
    """Whether the open file f, whoever made it, is a phone's backup, of this layout or another, or one cut short, by its first and its last
    bytes: no more of it is read, and nothing is opened."""
    head = f.read(len(crypto.STREAM))
    f.seek(max(0, f.seek(0, os.SEEK_END) - len(MAGIC)))
    tail = f.read(len(MAGIC))
    return head == crypto.STREAM or len(tail) == len(MAGIC) and tail[:-1] == MAGIC[:-1] and b"1" <= tail[-1:] <= b"9"


def _open_file(f, typed):
    """The open file f, whoever made it, opened with the password as typed, which only a file with one looks at: (what its
    keys' part holds, with the "password" that opened it, None for none; the archive's bytes, a piece at a time). Raises
    CannotRestore for one that isn't laid out as a backup or that the password doesn't open; a damaged archive raises as it's
    read."""
    head = f.read(19)
    size = f.seek(0, os.SEEK_END)
    f.seek(max(0, size - TAIL))
    tail, sealed = f.read(), head[:4] == crypto.STREAM
    mark, version = tail[-len(MAGIC):-1], tail[-1:]
    if mark == MAGIC[:-1] and version == b"1":
        raise CannotRestore("file", TEST_SAID)
    if mark == MAGIC[:-1] and MAGIC[-1:] < version <= b"9":
        raise CannotRestore("newer", NEWER_SAID)
    if tail[-len(MAGIC):] != MAGIC:   # one that begins as a backup is cut short; an empty one is all a stopped save left
        raise CannotRestore("file", DAMAGED_SAID if sealed or not size else NOT_OURS_SAID)
    length = int.from_bytes(tail[:4], "big")
    end = size - TAIL - length
    # the size of a chunk is the file's own word, and so much is read at once
    if not sealed or length > KEYS_MOST or end < 19 or int.from_bytes(head[15:], "big") != crypto.CHUNK:
        raise CannotRestore("file", DAMAGED_SAID)
    f.seek(end)
    held, text = _open_part(f.read(length), typed)
    outer = offsite.outer_key(held["file"])
    return {**held, "password": text}, crypto._stream_chunks(_First(f, end), {crypto.key_id(outer): outer})


def _opens_to(path, text, keys, at, sha256):
    """Whether the file at path, opened as a restore would, needs the password text, or none for None, and holds these keys
    to the records, in this order, this time and the archive with this SHA-256. Nothing is written. Anything damaged raises
    instead."""
    with open(path, "rb") as f:
        h = hashlib.sha256()
        held, pieces = _open_file(f, text)
        for piece in pieces:
            h.update(piece)
    return (held["password"], held["keys"], held["updated"], h.hexdigest()) == (text, keys, at, sha256)


def _lacks_said(missing, unread=()):
    """What a backup hasn't got of what the records name, in words, or None: the files that are gone (missing) and those in it as
    they are on this phone, damaged (unread), each {name: kind} as backup.create gives them."""
    out = [f"Missing on this phone, so not in this backup: {backup.missing_words(missing)}."] if missing else []
    if unread:
        out.append(f"Damaged on this phone, and as damaged in this backup: {backup.missing_words(unread)}.")
    return " ".join(out) or None


def _write(db, text, at, name):
    """The backup made at FOLDER/name, with the password text, None for none, whole and read back, with nothing else left
    there: SAVED_META's "revs" and "held", read before the copy is taken, so a change meanwhile counts as new, and its "lacks". Raises
    _Damaged for records a restore wouldn't take."""
    folder = _folder()
    os.makedirs(folder, mode=0o700)   # one still there couldn't be cleared: an error
    _refuse_damaged(db)
    noted, lacks, unread = {"revs": _revs(db), "held": _held(db)}, {}, {}
    archive, sealed = backup.create(dest=folder, lacks=lacks, unread=unread), os.path.join(folder, "sealed")
    noted["lacks"] = _lacks_said(lacks, unread)
    _comes_back(archive, folder)
    sha256 = offsite.sha256_of(archive)
    current, keys = crypto.keyring.load()
    keys, file_key = [current, *(k for k in keys.values() if k != current)], secrets.token_bytes(32)
    offsite.seal_file(archive, sealed, file_key)
    os.remove(archive)
    part = _keys_part(file_key, keys, at, text)
    with open(sealed, "ab") as f:
        f.write(part + len(part).to_bytes(4, "big") + MAGIC)
        f.flush()
        if not _opens_to(sealed, text, keys, at, sha256):
            raise ValueError("the finished file doesn't hold what was to be in it")
        crypto.replace_synced(f, sealed, os.path.join(folder, name))
    return noted


class _Damaged(Exception):
    """The records on this phone are damaged, so a backup of them couldn't be restored."""


def _refuse_damaged(db):
    """Raises _Damaged where SQLite's quick check finds fault with the database, but for an index that doesn't match its
    table: _check puts that right in a copy, as a restore does."""
    try:
        fine = phone._wrong_indexes(db, "quick_check") is not None
    except sqlite3.DatabaseError as e:
        if not _corrupt(e):
            raise
        fine = False
    if not fine:
        raise _Damaged


def _comes_back(archive, folder):
    """Whether a restore would take this archive, just made in folder, asked as it asks (_whole, _check), of a copy of its
    database that's deleted after. Raises _Damaged if not for what the records are, and another error for anything else."""
    manifest, copy, error = _whole(archive), os.path.join(folder, "check.db"), None
    with tarfile.open(archive, "r:gz") as tar:
        backup._extract_checked(tar, tar.getmember("sanguity.db"), copy, manifest)
    try:
        with contextlib.closing(sqlite3.connect(copy, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            _check(db)
    except (OSError, MemoryError, CannotRestore, *_BAD) as e:
        error = _why_not(e, None, "the check of the backup")   # raised below, so e isn't kept behind it
    if error:
        raise _Damaged if isinstance(error, CannotRestore) else error
    try:
        with contextlib.closing(sqlite3.connect(copy, isolation_level=None)) as db:
            profiles.check_folders(db)
    except SystemExit:   # a profile made while this was: nothing is damaged, and the next one has it
        error = ValueError("a profile was made meanwhile")
    if error:
        raise error
    for end in ("", "-wal", "-shm", "-journal"):
        phone._remove(copy + end)


def make(db):
    """Make a backup and offer it, in place of one offered before: {"name"}, and "said" where it lacks something (_lacks_said).
    Whatever stops it, nothing of it is left."""
    global _offered
    if not _making.acquire(blocking=False):
        raise Refused(409, BUSY_SAID)
    try:
        text = _kept(db)
        with _lock:   # done() clears the folder only while one is offered, so never under this one
            _offered = None
        need, now, whole, error = None, clock.now(), False, None
        at, name = int(now.timestamp()), f"Sanguity-backup-{now:%Y-%m-%d}.sanguity"
        try:
            _clear()
            need, free = _needed(), _free()
            if free < need:
                raise NoRoom(need, free)
            noted = _write(db, text, at, name)
            whole = True
        except _Damaged:
            error = Refused(409, DAMAGED_HERE_SAID)
        except (OSError, sqlite3.Error, ValueError, MemoryError, backup.BackupError, crypto.KeyError_, offsite.Refused,
                CannotRestore) as e:
            error = _why(e, need)   # raised below, so e, whose words may hold a path, isn't kept behind it
        finally:
            if not whole:
                _clear()
        if error:
            raise error
        with _lock:
            _offered = {"name": name, "at": at, **noted}
        return {"name": name, **({"said": noted["lacks"]} if noted["lacks"] else {})}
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
                    dbm.meta_set(db, SAVED_META, json.dumps({k: _offered[k] for k in ("at", "revs", "held", "lacks")}))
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


def _why_not(e, outside, what="the restore"):
    """The error for the app, for e, which stopped what: a new one, or one of this module's own, whose words are its.
    outside: the error the caller was handling as it asked for the restore, which Python puts behind e but isn't of it."""
    if isinstance(e, (CannotRestore, Refused)):
        e.__cause__ = e.__context__ = None
        return e
    why = [e]
    while (x := why[-1].__context__) is not None and x is not outside:   # SQLite undoes a write there's no room for
        why.append(x)                                                    # itself, so undoing it fails too
    if any(map(_is_full, why)):
        return NoRoom(None, None)
    log.error("%s stopped: %s", what, type(e).__name__)   # its words may hold a path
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
    under its own name, or gone from there. What the phone can't delete of the last one stays, with this one put in it: it must
    never keep the next start from going on."""
    shutil.rmtree(DISCARDED, ignore_errors=True)
    if folder is not None and os.path.lexists(folder):
        _rename(folder, os.path.join(DISCARDED, secrets.token_hex(4)) if os.path.lexists(DISCARDED) else DISCARDED)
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


def _whole(archive):
    """The manifest of an archive that's whole and that a phone made. Raises CannotRestore or backup.BackupError."""
    if _from_newer(archive):
        raise CannotRestore("newer", NEWER_SAID)
    manifest = backup.verify(archive)
    if not backup.seal_state(manifest) or any(type(manifest.get(k)) is not int for k in ("format", "schema")):
        raise CannotRestore("file", DAMAGED_SAID)   # a phone's always has a seal
    if any(name in backup.CONTENTS for name in manifest["files"]):   # a file where a folder goes
        raise CannotRestore("file", DAMAGED_SAID)
    return manifest


def _unpack(pieces, size):
    """The archive in pieces, of a file of size bytes that opened, checked, and the records in it, and nothing else,
    written in RESTORING. The keys in use are the file's."""
    archive = os.path.join(RESTORING, "archive")
    _room(2 * size)   # the archive, and at least as much out of it
    with os.fdopen(os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        for piece in pieces:
            out.write(piece)
    manifest = _whole(archive)
    with tarfile.open(archive, "r:gz") as tar:
        ours = [m for m in tar.getmembers() if m.name.split("/")[0] in ("sanguity.db", *backup.CONTENTS)]
        size = os.path.getsize(archive)
        # the database twice: bringing it up to date can write as much again
        _room(size + sum(m.size * (2 if m.name == "sanguity.db" else 1) for m in ours), size)
        for m in ours:
            backup._extract_checked(tar, m, os.path.join(RESTORING, *m.name.split("/")), manifest)
    os.remove(archive)


_KINDS = {"TEXT": str, "INTEGER": int, "BLOB": bytes}   # what a column of each type holds as Python reads it
_MOST = 1 << 53   # far past any number or id a phone could have reached, and far enough from SQLite's last to go on counting
_PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")   # a file's own name, never one that leads out of its folder


def _rows_fit(db, version):
    """Whether the tables hold what a database at that schema version does: its columns, and in each its own kind of value.
    SQLite keeps bytes or a word where a number or text goes, a fraction or infinity in a whole number's place, and text no one
    can decode, all of which stop whatever reads them. So every value is read, once. Nor may a number, or the ids given out,
    be past _MOST: SQLite gives no id after its last."""
    with contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as fresh:
        for sql in dbm.SCHEMA[:version]:
            fresh.executescript(sql)
        tables = {t: fresh.execute(f'PRAGMA table_info("{t}")').fetchall() for t, in fresh.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite~_%' ESCAPE '~'").fetchall()}
    for table, columns in tables.items():
        names = [name for _, name, *_ in columns]
        if [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')] != names:
            return False
        fits = [(_KINDS.get(kind, object), not needed) for _, _, kind, needed, _, _ in columns]
        for row in db.execute("SELECT {} FROM {}".format(", ".join(f'"{n}"' for n in names), f'"{table}"')):
            if not all(may_lack if v is None else isinstance(v, kind) and (type(v) is not int or -_MOST <= v <= _MOST)
                       for v, (kind, may_lack) in zip(row, fits)):
                return False
    counts = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():   # an older version's has none
        counts = [seq for seq, in db.execute("SELECT seq FROM sqlite_sequence")]
    counts += [int(slot) for slot in watch_keys.deleted(db) if slot.isdigit()]   # a new profile's id is past these too
    return all(type(n) is int and 0 <= n <= _MOST for n in counts)


def _plain(name):
    return isinstance(name, str) and _PLAIN.fullmatch(name) is not None


def _listed(e):
    """Whether e is a file as an upload's list has it: its own name, its path in the upload, its size."""
    return isinstance(e, dict) and _plain(e.get("f")) and isinstance(e.get("p"), str) and type(e.get("n")) is int


def _files_inside(db):
    """Whether every file a row names is in the folder it belongs in, as anyone can write a row. Nothing is passed over for its
    state, as that can change, and a list of files the keys don't open stops the restore. A document's path they don't open
    can't be followed anywhere, so it may stay."""
    have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def rows(table, columns):   # none for a table an older version doesn't have
        return db.execute(f"SELECT {columns} FROM {table}") if table in have else ()
    for table, column in (("journal_photos", "file"), ("upload_files", "file"), ("insurance_plans", "front"),
                          ("insurance_plans", "back")):
        if not all(name is None or _plain(name) for name, in rows(table, column)):
            return False
    for sealed, in rows("uploads", "manifest"):
        files = json.loads(crypto.dec(sealed)) if sealed else []
        if not isinstance(files, list) or not all(map(_listed, files)):
            return False
    folders = phone._folders_noted(db)

    def own(path, pid):   # in the profile's folder, wherever that was: phone.follow_folder moves it from there
        place = phone._place_in(path, folders)
        return place is not None and place.startswith(f"profiles/{pid}/") and bool(backup._safe_name(place))
    for pid, sealed in rows("documents", "profile_id, path"):
        with contextlib.suppress(crypto.KeyError_, ValueError):
            if not own(crypto.dec(sealed), pid):
                return False
    if not all(path is None or own(path, pid) for pid, path in rows("profiles", "id, watch_file")):
        return False
    for key, sealed in rows("settings", "key, sealed"):
        if key != watch_keys.KEY or sealed is None:
            continue
        held = json.loads(crypto.dec(sealed))   # the folder a watch's own data comes in is named by its slot, a number or ""
        if not isinstance(held, dict) or not isinstance(slot := held.get("slot"), str) or not re.fullmatch("[0-9]{0,19}", slot):
            return False
    return True


def _sound(db):
    """Whether SQLite finds no fault in the database, once its indexes are made again if it did: a phone opens and makes backups
    with a wrong one, each of which has it too. What a table lost and they still have is noted first, as at a start
    (phone._mended): the files beside this database have it, and none goes by what it says."""
    from . import phone_damage
    def ok():
        return [tuple(r) for r in db.execute("PRAGMA integrity_check(1)")] == [("ok",)]
    if ok():
        return True
    wrong = phone._wrong_indexes(db)
    lost = phone_damage.left_out(db, wrong) if wrong else None
    noted = lost is None or phone_damage.note(db, lost)
    db.execute("REINDEX")
    return (noted or phone_damage.note(db, lost)) and ok()   # (the index of meta may have been a wrong one)


def _drop_unreadable(db):
    """The person's own settings that can't be read, taken out: such a one costs that setting and not the backup."""
    from . import settings
    for r in db.execute("SELECT id, value, sealed FROM settings WHERE user_id IS NOT NULL").fetchall():
        try:
            settings._load(r)
        except (crypto.KeyError_, ValueError, TypeError, RecursionError):
            db.execute("DELETE FROM settings WHERE id=?", (r["id"],))


def _screen_opens(db):
    """Whether the first screen can be answered from the database (main.me), once it's the one in use: what that reads is read
    here, which raises where a value doesn't read. main.me itself would read the data still in use too, and give what's damaged
    its default, which a backup brought back has no need of. Nor may the person be held at a step a phone has no screen for: a new
    password, a second factor, a sign-in provider."""
    from . import demo, main, oidc, settings   # main imports this module
    s, met = phone.session(db), []
    if main._phones_profiles(db, met.append)[1] or met:
        return False
    demo.profile_id(db)
    settings.stored(db, "user", uid=s["id"])
    return not (s["must_change_pw"] or accounts.two_factor_required(db) or oidc.configured(oidc.load(db))
                or settings.stored(db, "install").get("offsite.kind", "off") != "off")


def _pepper_reads(db):
    """Whether the next start can read the pepper the database has (atrest.load_pepper)."""
    if not backup._pepper(db, "main"):
        return False
    try:
        return bool(atrest.read_pepper(dbm.meta_get(db, "pepper")))
    except ValueError:
        return False


def _check(db):
    """The database of a backup, a copy of its own, checked to be a phone's own and nothing more, to name no file outside its
    folder and to open on the first screen; brought up to date on the way, and less the settings that can't be read. A restore
    asks this, and so does making a backup, of what it packed. Raises CannotRestore, or one of _BAD."""
    try:
        dbm._refuse_newer(db)
    except SystemExit:
        raise CannotRestore("newer", NEWER_SAID) from None
    version, newest = phone._version(db), len(dbm.SCHEMA)
    backup._refuse_foreign(db, version)   # before a step runs: a trigger added to it would run too
    if not _sound(db):   # before anything reads the tables
        raise CannotRestore("file", DAMAGED_SAID)
    if version < newest and not (_rows_fit(db, version) and _files_inside(db)):
        raise CannotRestore("file", DAMAGED_SAID)
    dbm.upgrade(db)
    backup._refuse_foreign(db, newest)
    if not (_rows_fit(db, newest) and _files_inside(db)):   # first, so what's asked next can count on it
        raise CannotRestore("file", DAMAGED_SAID)
    _drop_unreadable(db)
    person = db.execute("SELECT 1 FROM users WHERE id=? AND NOT disabled AND NOT is_admin", (phone.person_id(db),)).fetchone()
    if (phone._not_own(db) or not person or not _pepper_reads(db)   # or one the engine wouldn't open
            or not _screen_opens(db)):
        raise CannotRestore("file", DAMAGED_SAID)


def _make_ready(text, at):
    """RESTORING's database, checked (_check), made the one to open: with no sign-in, the password that opened the file (text,
    None for none) in place of its own, and the backup itself as the last one saved, with what it lacks (a damaged file isn't looked for)."""
    path = os.path.join(RESTORING, "sanguity.db")
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        _check(db)
        try:
            profiles.check_folders(db, RESTORING)   # as each start does, which would stop there every time
        except SystemExit:
            raise CannotRestore("file", DAMAGED_SAID) from None
    backup._ready(path, None)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")   # as dbm.connect's: the password it had is zeroed, not only let go
        here = backup._data_files(RESTORING)
        lacks = _lacks_said({n: kind for n, kind in backup.named_files(db).items() if n not in here})
        with dbm.transaction(db):
            dbm.meta_set(db, PASSWORD_META, None if text is None else crypto.enc(text))
            dbm.meta_set(db, SAVED_META, json.dumps({"at": at, "revs": _revs(db), "held": _held(db), "lacks": lacks}))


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


def _write_ready(keys):
    """RESTORING is whole: said in it, once everything else in it is on disk."""
    _all_on_disk()
    path = os.path.join(RESTORING, READY)
    with os.fdopen(os.open(path + ".part", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as f:
        json.dump({"keys": [crypto.key_id(k).hex() for k in keys]}, f)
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
            if not db.execute("SELECT 1 FROM profiles NOT INDEXED LIMIT 1").fetchone():   # (an index can lack one)
                return False
            return atrest.key_opens(db) is not False
    except sqlite3.Error as e:
        code = getattr(e, "sqlite_errorcode", None) or 0
        if code & 0xff in _PHONES and code not in _UNREADABLE or _is_full(e):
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
def restore(path, password=None, replace=False):
    """With the engine stopped: the backup file at path, the app's own copy, unpacked and checked in RESTORING, with the
    password as it was typed where the file has one: (keys, kept, records), its keys, the current one first, for the app to
    keep, in front of the ones it has, and give before_start. The data in use isn't touched.

    kept: only the key was lost. Those keys open the person's own records here, which may be newer than the backup, so nothing
    is unpacked, and before_start opens them as they are. Ones moved aside for another restore are the data folder again. The
    file stays then, until before_start, so that the app can ask whether the backup is to take their place, and ask this again
    with replace.
    replace: the person said that it is to. What's here is never kept then, whether its keys open it or not, and never asked:
    it's moved aside as any other is, and goes only once the backup has opened (opened).
    records: whether there were, or may have been, records on this phone as this was asked (phone.holds_records).

    A restore that waits is cleared once this file's keys and the first piece of its archive open (kept: its keys), not
    before. Damage further in, or in what the archive holds, is found after that, so it's gone then; the data in use still
    isn't touched. The file is deleted once it's unpacked; whatever stops this leaves it, so another password can be tried. Raises
    CannotRestore, NoRoom, or OSError without a path in its words, nor in an error behind it."""
    outside, error = sys.exception(), None   # error: raised outside its except, so the one it's for isn't kept behind it
    before, half = crypto.keyring._handed, False
    try:
        with open(path, "rb") as f:
            held, pieces = _open_file(f, password)
            if held["updated"] > offsite.CALENDAR_END:
                raise CannotRestore("file", DAMAGED_SAID)
            crypto.keyring.hand_over(held["keys"])
            records, own = phone.holds_records(), _whose()
            kept = not replace and own is not None and _keys_open(own)
            if not kept:   # a file that's wrong from the start clears nothing
                pieces = itertools.chain([next(pieces)], pieces)
            _discard(RESTORING)   # when kept too: with the same first key, before_start would put it in place
            if not kept:
                half = True
                os.mkdir(RESTORING, 0o700)
                _unpack(pieces, os.fstat(f.fileno()).st_size)   # (asked of what is open: the file may be gone by now)
        if not kept:
            _make_ready(held["password"], held["updated"])
            _write_ready(held["keys"])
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
    if not kept:
        with contextlib.suppress(OSError):   # it's done all the same, and before_start clears the file too
            phone._remove(path)
    return held["keys"], kept, records


def _refuse_names(db):
    """Raises CannotRestore for a backup's database that a later version made, and BackupError for one with something in it a phone never makes."""
    try:
        dbm._refuse_newer(db)
    except SystemExit:
        raise CannotRestore("newer", NEWER_SAID) from None
    backup._refuse_foreign(db, phone._version(db))


def _whose_said(names, more):
    """The backup's people in a sentence. Whoever made the file wrote the names."""
    if not names:
        return f"This backup has the records of {more:,} {'person' if more == 1 else 'people'}." if more else "This backup has nobody's records."
    of = [bidi.quoted(n) for n in names] + ([f"{more:,} more"] if more else [])
    return f"This backup has the records of {' and '.join(x for x in (', '.join(of[:-1]), of[-1]) if x)}."


_looking = threading.Lock()   # held while look() has its folder


@phone._no_path
def look(path, password=None):
    """Whose records the backup file at path has and when it was saved, so the app can ask before it takes the place of what's here: {"names": at
    most NAMED, "more": how many people besides, "saved": "YYYY-MM-DDTHH:MM" on the phone's clock, "said"}. password: as it was typed.

    Nothing here is asked, opened or changed, and no key handed over, so the engine may be open. The file stays. Only its database is taken out, into
    a folder that goes again. Raises what restore does, for the file or the password; restore then checks all that's in it, and may still refuse."""
    outside, error, folder = sys.exception(), None, os.path.join(tempfile.gettempdir(), LOOKING)
    with _looking:
        try:
            with open(path, "rb") as f:
                held, pieces = _open_file(f, password)
                if held["updated"] > offsite.CALENDAR_END:
                    raise CannotRestore("file", DAMAGED_SAID)
                shutil.rmtree(folder, ignore_errors=True)
                os.mkdir(folder, 0o700)
                names, more = _people_in(pieces, os.fstat(f.fileno()).st_size, folder)
            saved = f"{datetime.datetime.fromtimestamp(held['updated']):%Y-%m-%dT%H:%M}"
        except (OSError, MemoryError, CannotRestore, Refused, *_BAD) as e:
            error = _why_not(e, outside, "the look into a backup")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    if error:
        raise error
    return {"names": names, "more": more, "saved": saved, "said": f"{_whose_said(names, more)} It was saved on {plainwords.moment_said(saved)}."}


def _people_in(pieces, size, folder):
    """(the first names, how many more people there are) of the archive in pieces, of a file of size bytes, its database taken out into folder."""
    archive, path = os.path.join(folder, "archive"), os.path.join(folder, "sanguity.db")

    def room(need):
        if (free := _free()) < need:
            raise NoRoom(need, free)
    room(size)
    with open(archive, "xb") as out:
        for piece in pieces:
            out.write(piece)
    if _from_newer(archive):
        raise CannotRestore("newer", NEWER_SAID)
    manifest = backup.verify(archive)
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.getmember("sanguity.db")
        room(member.size)
        backup._extract_checked(tar, member, path, manifest)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        _refuse_names(db)
        rows = db.execute("SELECT typeof(name), substr(name, 1, 1000) FROM profiles NOT INDEXED ORDER BY id LIMIT 1000").fetchall()
        if any(kind != "text" for kind, _ in rows):
            raise CannotRestore("file", DAMAGED_SAID)
        names = [plainwords.cut(n, NAME_MOST) for _, name in rows if (n := bidi.quoted(plainwords.line(name), 1000)[1:-1])][:NAMED]
        return names, db.execute("SELECT count(*) FROM profiles NOT INDEXED").fetchone()[0] - len(names)


def _keys_of(folder):
    """The ids of the keys a whole restore in folder opens with, the current one's first; [] with none there that hasn't opened
    yet."""
    try:
        with open(os.path.join(folder, READY), encoding="ascii") as f:
            said = json.load(f)
        ids = said["keys"] if "keys" in said else [said["key"]]   # (the first alone, as an earlier version wrote it)
        return ids if isinstance(ids, list) and all(isinstance(k, str) for k in ids) else []
    except (FileNotFoundError, NotADirectoryError, ValueError, TypeError, LookupError):
        return []


@phone._no_path
def restored_waiting():
    """Whether a restore is whole and its data hasn't opened yet: it waits for before_start, or is in place and no start on
    it has got as far as opened. While it's so the app makes no new key, and offers another backup if this one doesn't
    open. Still true if the phone stopped opened before its last step; the next start that works ends it."""
    return bool(_keys_of(RESTORING)) or _unopened()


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
    with phone._looked_at(config.DB_PATH) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
            return False
        sealed = dbm.meta_get(db, "pepper")
    try:
        crypto.dec(sealed)
    except (crypto.KeyError_, ValueError):
        return True
    return False


def _clear_temporary():
    """What a stop left in the temporary folder: a backup half made, what was taken out of one to look at, and the file to restore. By TMPDIR where it's set, as
    on a full phone Python finds no temporary folder it can use, and what's left there would keep it full."""
    folder = os.environ.get("TMPDIR")
    if not folder:
        with contextlib.suppress(FileNotFoundError):
            folder = tempfile.gettempdir()
    if folder:
        for name in (FOLDER, LOOKING):
            shutil.rmtree(os.path.join(folder, name), ignore_errors=True)
        with contextlib.suppress(OSError):
            os.remove(os.path.join(folder, INCOMING))


def _forget():
    """What this process still knows of the data it had open: other records can have the same profile ids and revisions."""
    global _offered
    from . import look, once, phone_words, records, settings
    with _lock:
        _offered = None
    once.forget()
    phone_words.forget()
    records.forget()
    look._cache.clear()
    settings._vw_kept.clear()


def _put_back(ids):
    """The person's own data, moved aside for a restore, is the data folder again unless the restored data's keys are all among
    these, by their ids: one is gone, or never was kept. Nothing was ever added to that data, as it hasn't opened."""
    need = set(_keys_of(config.DATA_DIR))
    if os.path.lexists(REPLACED) and (not need or not need <= set(ids) if _unopened() else not phone.may_hold()):
        _own_back()


@phone._no_path
def before_start(keys):
    """Before each start of the engine, with it stopped: the keys handed over; a restore that waits for the first of them put
    in place, if the others it needs are there too, as what it replaces goes once it has opened; and what a stop left cleared: a
    restore half made or for other keys, a backup, the file to restore. A
    database the keys don't open is cleared too if it has no profile, as it's nobody's; never one that has, or may
    (phone.may_hold). Raises ValueError for keys that aren't, as Keyring.hand_over does, before anything is changed,
    and OSError."""
    crypto.keyring.hand_over(keys)
    ids = [crypto.key_id(k).hex() for k in keys]
    _forget()
    _clear_temporary()
    _discard()
    if (need := _keys_of(RESTORING)) and need[0] == ids[0] and set(need) <= set(ids):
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
    either stays: records added from now on must never be taken for a restore that hasn't opened. And SQLite's DatabaseError
    (phone.stop_unless_sound), with both as they were, if the restored database isn't sound: what it replaced may be better. So
    too where it couldn't be checked, though by then that was tried twice: gone on without the mark, nothing would say later
    what REPLACED is, and with it, what's added now would go with the restored data at the next restore."""
    if _unopened():
        if os.path.lexists(REPLACED):
            phone.stop_unless_sound()
        _discard(REPLACED)
        mark = os.path.join(config.DATA_DIR, READY)
        os.remove(mark)
        crypto._sync_folder(mark)   # else a power cut could bring it back; one that can't be synced stops nothing
