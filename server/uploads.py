"""Uploads: the raw files of an import, as the browser sent them (issue #19). Importing them is #20's job.

An upload belongs to a profile. The browser creates one, sends its files one request each (PUT, the body is the
file), then finishes it; a zip it sent is unpacked here, on the server, at that point. From then on the upload is
"ready", and its files stay as the import's raw files: they are in "Export everything", in backups, and go with
the profile when it is deleted. Once an import job has read it, it goes when no job holds it any more (#547): with
the job that ends without an import (jobs.py), or else at the next start (cleanup). One sent from the page that no job
ever read and no record holds (a file attached to a record typed in that was never saved, an upload whose import was
never started) goes at the first start a day on, as one still receiving does (#933).

On disk, profiles/<id>/uploads/<upload id>/ holds each file sealed as an encrypted stream (crypto.StreamWriter)
under a random name. Which name holds which path is in the database, encrypted: while receiving, one row per file
in upload_files; once ready, the upload's manifest. So the folder says nothing about whose records these are.

  create(db, pid, user_id) -> upload_id
  add_file(db, pid, upload_id, relpath, stream) -> {"path", "bytes"}   stream: a file-like object or bytes pieces
  finish(db, pid, upload_id) -> {"files", "bytes"}                     state "ready"
  manifest(db, pid, upload_id) -> [relpath]
  with open_plain(db, pid, upload_id) as files: {relpath: absolute path}   decrypted copies in a private temporary
                                                                           folder, removed when the block ends (and
                                                                           at the next start after a hard stop, #1537)
  discard(db, pid, upload_id)
  drop_files(db, pid, upload_id, relpaths)                             some of a ready upload's files taken out (#918)
  take_out(db, pid, upload_id, relpaths=None)                          the same in the caller's transaction, discarded
                                                                       once none is left (#1164); all of it (#1826)

Limits (config.UPLOAD_*): bytes per file, bytes and files per upload (counted after unpacking), and how much a
file unpacked from a zip may be bigger than it was compressed.
"""
import contextlib, errno, json, os, queue, re, secrets, shutil, sqlite3, stat, tempfile, threading, unicodedata, zipfile, zlib

from . import bidi, config, crypto, db as dbm, handed, profiles as prof
from .importers import common

try:
    import fcntl
except ImportError:   # Windows (development only): no folder is held as in use, and sweep_plain does nothing
    fcntl = None

STALE = 86400   # an upload still receiving after this long was abandoned: removed at the next start
UNPACKED = "__MACOSX/"   # resource forks macOS adds to zips it makes; not records


class UploadError(Exception):
    """Refused, with a message for the person and an HTTP status."""
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _size(n):
    for unit, b in (("GB", 2**30), ("MB", 2**20), ("KB", 2**10)):
        if n >= b:
            v = n / b
            return f"{v:.0f} {unit}" if v >= 10 or v == int(v) else f"{v:.1f} {unit}"
    return f"{n} bytes"


def max_file():
    return config.setting("UPLOAD_MAX_FILE_MB") * config.MB   # (read at each use, as every limit here: config.setting)


def max_total():
    return config.setting("UPLOAD_MAX_TOTAL_MB") * config.MB


def limits():
    return {"file_bytes": max_file(), "total_bytes": max_total(), "files": config.setting("UPLOAD_MAX_FILES")}


def folder(pid, upload_id):
    return os.path.join(prof.profile_dir(pid), "uploads", str(int(upload_id)))


# ---------------------------------------------------------------- paths

_DRIVE = re.compile(r"^[A-Za-z]:")


def clean_path(path):
    """A relative path inside the upload, normalised ("a//./b" is "a/b", Unicode NFC), or UploadError. Refused:
    absolute paths, "..", drive letters, NUL and other control characters, backslashes."""
    if not isinstance(path, str) or not path.strip():
        raise UploadError("A file needs a name.")
    if "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise UploadError(f"Not allowed in a file name: a backslash or a control character ({path[:200]!r}).")
    path = unicodedata.normalize("NFC", path)
    if path.startswith("/") or _DRIVE.match(path):
        raise UploadError(f"Only relative paths can be uploaded ({path[:200]!r}).")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts:
        raise UploadError("A file needs a name.")
    if ".." in parts:
        raise UploadError(f"A path can't go up a folder with .. ({path[:200]!r}).")
    if len(path) > 1024 or len(parts) > 32 or any(len(p.encode("utf-8")) > 255 for p in parts):
        raise UploadError(f"That path is too long ({path[:200]!r}).")
    return "/".join(parts)


def _key(upload_id, rel):
    return crypto.keyed_name(f"{int(upload_id)}/{rel.casefold()}")


def _conflict(paths):
    """The first path that clashes with another: the same path in other letter cases, or a file where another
    path needs a folder ("a" and "a/b"). None if there's none."""
    names, dirs = {}, {}
    for p in paths:
        cf = p.casefold()
        if cf in names or cf in dirs:
            return p
        names[cf] = p
        parts = cf.split("/")
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            if d in names:
                return p
            dirs[d] = p
    return None


# ---------------------------------------------------------------- the upload's row

def _row(db, pid, upload_id):
    r = db.execute("SELECT * FROM uploads WHERE id=? AND profile_id=?", (upload_id, pid)).fetchone()
    if not r:
        raise UploadError("No such upload.", 404)
    return r


def _receiving(db, pid, upload_id):
    r = _row(db, pid, upload_id)
    if r["state"] != "receiving":
        raise UploadError("This upload is finished already." if r["state"] == "ready" else "This upload was discarded.", 409)
    return r


def _pending(db, upload_id):
    return [{"f": r["file"], "p": crypto.dec(r["path"]), "n": r["bytes"]}
            for r in db.execute("SELECT file, path, bytes FROM upload_files WHERE upload_id=? ORDER BY rowid", (upload_id,))]


def _entries(db, pid, upload_id):
    r = _row(db, pid, upload_id)
    if r["state"] == "receiving":
        return r, _pending(db, upload_id)
    return r, json.loads(crypto.dec(r["manifest"])) if r["manifest"] else []


def info(db, pid, upload_id, hide=None):
    """An upload's state, counts and paths; hide(path) -> True: a file left out of all three (visit-prep 8, re-review B:
    an export's prep/only-me.json, its uploader's own, to everyone else; export.shown_upload)."""
    r, entries = _entries(db, pid, upload_id)
    gone = [e for e in entries if hide(e["p"])] if hide else []
    files = len(entries) if r["state"] == "receiving" else r["files"]
    return {"id": r["id"], "state": r["state"], "created": r["created"],
            "files": max(0, (files or 0) - len(gone)) if gone else files,
            "bytes": max(0, (r["bytes"] or 0) - sum(e.get("n") or 0 for e in gone)) if gone else r["bytes"],
            "paths": [e["p"] for e in entries if e not in gone]}


# ---------------------------------------------------------------- receiving

LOADED = 2   # (#1729) uploads.put_back of an upload the profile's loaded export put back: its undo discards it


def create(db, pid, user_id, put_back=False):
    """A new, empty upload for profile pid. user_id: who uploads (None: the command line). put_back: an export's
    upload, put back as it was by server.manage import (export.import_archive): kept though no job reads it (#944).
    LOADED while the export that put it back is the profile's loaded one; 1 once another is loaded (which replaced its
    records) and for those put back before #1729, whose load can't be told: an undo never discards those."""
    with contextlib.nullcontext() if db.in_transaction else dbm.step(db):   # (a caller's own transaction, kept)
        cur = db.execute("INSERT INTO uploads(profile_id, created, created_by, state, put_back) VALUES(?, ?, ?, 'receiving', ?)",
                         (pid, dbm.now(), user_id, int(put_back)))
        os.makedirs(folder(pid, cur.lastrowid), mode=0o700, exist_ok=True)
    return cur.lastrowid


def _pieces(stream):
    if hasattr(stream, "read"):
        while piece := stream.read(crypto.CHUNK):
            yield piece
    else:
        for piece in stream:
            if piece:
                yield piece


def too_big(file_limit_binds):
    return UploadError(f"A file can be at most {_size(max_file())}." if file_limit_binds else
                       f"An upload can hold at most {_size(max_total())} altogether.", 413)


def fits(files):
    """(#1056) Whether an upload of these (path, bytes) pairs, kept as they are (no zip unpacked), would be taken here:
    UploadError as add_file and finish would refuse it, before any of it is written."""
    if len(files) > config.setting("UPLOAD_MAX_FILES"):
        raise UploadError(f"An upload can hold at most {config.setting('UPLOAD_MAX_FILES')} files.", 413)
    paths = [clean_path(p) for p, _ in files]
    if any(n > max_file() for _, n in files):
        raise too_big(True)
    if sum(n for _, n in files) > max_total():
        raise too_big(False)
    if (clash := _conflict(paths)):
        raise UploadError(f"{_named(clash)} clashes with another file in this upload (the same name, or a file named like a "
                          "folder).", 409)


def _new_file():
    """A new random name for a file in an upload's folder."""
    return secrets.token_hex(16)


def add_file(db, pid, upload_id, relpath, stream):
    """Store one file of the upload, sealed, a piece at a time. Refused (and nothing kept) past the limits, for a
    path that's already in it, or once the upload is finished."""
    rel = clean_path(relpath)
    r = _receiving(db, pid, upload_id)
    if r["files"] >= config.setting("UPLOAD_MAX_FILES"):
        raise UploadError(f"An upload can hold at most {config.setting('UPLOAD_MAX_FILES')} files.", 413)
    key, dest = _key(upload_id, rel), folder(pid, upload_id)
    if db.execute("SELECT 1 FROM upload_files WHERE upload_id=? AND name=?", (upload_id, key)).fetchone():
        raise UploadError(f"{_named(rel)} is in this upload already.", 409)
    room = max_total() - r["bytes"]
    limit = min(max_file(), room)
    name = _new_file()
    path = os.path.join(dest, name)
    os.makedirs(dest, mode=0o700, exist_ok=True)
    with crypto.StreamWriter(path) as w:
        for piece in _pieces(stream):
            if w.size + len(piece) > limit:
                raise too_big(max_file() <= room)
            w.write(piece)
    try:
        with dbm.step(db):   # counted under the write lock, so files sent at once can't pass the limits together
            r = _receiving(db, pid, upload_id)
            if r["files"] >= config.setting("UPLOAD_MAX_FILES"):
                raise UploadError(f"An upload can hold at most {config.setting('UPLOAD_MAX_FILES')} files.", 413)
            if r["bytes"] + w.size > max_total():
                raise too_big(False)
            try:
                db.execute("INSERT INTO upload_files(upload_id, name, file, path, bytes) VALUES(?, ?, ?, ?, ?)",
                           (upload_id, key, name, crypto.enc(rel), w.size))
            except sqlite3.IntegrityError:
                raise UploadError(f"{_named(rel)} is in this upload already.", 409) from None
            db.execute("UPDATE uploads SET files=files+1, bytes=bytes+? WHERE id=?", (w.size, upload_id))
    except BaseException:
        _remove(path)
        raise
    return {"path": rel, "bytes": w.size}


def _remove(path):
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


# ---------------------------------------------------------------- finishing: zips are unpacked here

def empty(name):
    return f"{name} is empty: there's nothing in it to read."


def _is_zip(path):
    for piece in crypto.iter_file(path, 4):
        return piece[:4] in (b"PK\x03\x04", b"PK\x05\x06")   # a zip, or an empty one
    return False


OPENED_PACKINGS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2)   # the packings ordinary zips use
MAX_ZIP_LISTING = 32 * 1024 ** 2   # bytes of a zip's own list of its files
MAX_ZIP_ENTRIES = 200_000   # entries in that list, folders too: each is held while the list is read


def zip_listing(path):
    """(entries, bytes) of a zip's own list of its files, as its last bytes say (zip64's too); (0, 0) when it has none
    to find. Read before the list is, which holds a ZipInfo for each."""
    with handed.opened(path) as f:
        end = zipfile._EndRecData(f)
    return (end[zipfile._ECD_ENTRIES_TOTAL], end[zipfile._ECD_SIZE]) if end else (0, 0)


def _unzip(upload_id, dest, entry, prefix, files_left, bytes_left, out):
    """Unpack the zip `entry` (a pending file) into dest as new sealed files, appended to out as manifest entries: what
    _unpacked gives of it, or refuses. In phone mode the phone app's reader opens it (unpacking), and this side checks what
    comes back (_Arriving). Returns how many bytes are left."""
    zname = entry["p"]
    # room for its decrypted copy first (#1536), as open_plain checks: the TrueNAS app's /tmp is a small tmpfs
    need = entry.get("n") or _size_of(os.path.join(dest, entry["f"]))
    free = shutil.disk_usage(tempfile.gettempdir()).free
    if need > free:
        raise UploadError(no_room(need, free), 507)

    def full():   # (something else filled it meanwhile)
        return UploadError(no_room(need, shutil.disk_usage(tempfile.gettempdir()).free), 507)
    if config.PHONE:
        with contextlib.ExitStack() as stack:
            try:
                (span,) = stack.enter_context(plain_spans([(zname, os.path.join(dest, entry["f"]))]))
            except OSError as x:
                if x.errno != errno.ENOSPC:
                    raise
                raise full() from None
            with _Arriving(dest, out, bytes_left) as arriving:
                _unzip_apart(span, zname, prefix, files_left, bytes_left, arriving)
            return bytes_left - arriving.size
    with plain_folder("sanguity-unzip-") as work:   # the zip's plaintext, never kept
        plain = os.path.join(work, "upload.zip")
        try:
            crypto.decrypt_to(os.path.join(dest, entry["f"]), plain)
        except OSError as x:
            if x.errno != errno.ENOSPC:
                raise
            raise full() from None
        with _Arriving(dest, out, bytes_left) as arriving:
            for x in _unpacked(plain, zname, prefix, files_left, bytes_left, arriving.whole):
                arriving.take(x)
        return bytes_left - arriving.size


def _named(name):
    """A file's name within a refusal; on a phone told from the app's own words, as anyone may have written it."""
    return bidi.quoted(name) if config.PHONE else name


def _unpacked(file, zname, prefix, files_left, bytes_left, ended=None):
    """What a zip (a path, or a handed.Handed) holds, as it's unpacked: how many files; then each one's path in the
    upload, and its bytes a piece at a time. ended: called after each one's last piece, before the next is looked at.
    Symlinks, absolute or .. entries, encrypted entries, and more files or bytes than are left are refused; so is
    an entry that unpacks to more than UPLOAD_MAX_ZIP_RATIO times its compressed size, counting what is actually
    unpacked, not the size its header claims (common.unpacks_too_far, the one rule for every zip). Zips inside are kept as
    files: an importer that opens one holds it to the same rule (common.read_member, #1186)."""
    zname = _named(zname)
    try:
        zsize = handed.size(file)
        entries, listed = zip_listing(file)
        if listed > MAX_ZIP_LISTING or entries > MAX_ZIP_ENTRIES:
            raise UploadError(f"{zname} lists far more files than an upload can hold, so it was refused.", 413)
        with handed.opened(file) as f, zipfile.ZipFile(f) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir() and not i.filename.startswith(UNPACKED)]
            # (#1437) one with none adds nothing; said to be empty when it's all there is (finish's total)
            if infos and len(infos) > files_left:
                raise UploadError(f"{zname} holds {len(infos)} files: more than an upload can hold "
                                  f"({config.setting('UPLOAD_MAX_FILES')} files).", 413)
            yield len(infos)
            for i in infos:
                if stat.S_ISLNK(i.external_attr >> 16):
                    raise UploadError(f"{zname} holds a symbolic link ({_named(i.filename[:200])}), which isn't allowed.")
                if i.compress_type not in OPENED_PACKINGS:
                    raise UploadError(f"{zname} is packed in a way Sanguity doesn't open: make it again as an ordinary zip.")
                if i.flag_bits & 0x1:
                    raise UploadError(f"{zname} is password-protected. Upload it unprotected.")
                try:
                    rel = clean_path(prefix + clean_path(i.filename))
                except UploadError as e:
                    raise UploadError(f"{zname}: {e}") from None
                yield rel
                n, limit = 0, min(max_file(), bytes_left)
                with zf.open(i) as src:
                    while piece := src.read(crypto.CHUNK):
                        n += len(piece)
                        if n > limit:
                            raise too_big(max_file() <= bytes_left)
                        if common.unpacks_too_far(n, i, zsize, config.setting("UPLOAD_MAX_ZIP_RATIO")):
                            raise UploadError(f"{zname} unpacks to far more than its size (at {_named(i.filename[:200])}): "
                                              "it looks like a zip bomb, so it was refused.", 413)
                        yield piece
                if ended:
                    ended()
                bytes_left -= n
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError) as e:
        raise UploadError(zname + HALF_SAID if config.PHONE else f"{zname} can't be unpacked ({e}).") from None


HALF_SAID = " can't be unpacked. It may be incomplete: get it again, then add it. Nothing was saved."   # (in phone mode)
PHONE_FULL_SAID = ("There isn't enough space on this phone to unpack this: it needs more than {} free. Nothing was saved. "
                   "Free some space, then add it again.")


class _Arriving:
    """A zip's files as they're unpacked (take: what _unpacked gives), each sealed into dest under a random name and
    appended to out once it's whole; size: their bytes so far. An error leaves out no half-written one."""

    def __init__(self, dest, out, bytes_left):
        self.dest, self.out, self.bytes_left = dest, out, bytes_left
        self.said, self.n, self.size, self.rel, self.name, self.w = None, 0, 0, None, None, None

    def take(self, x):
        if isinstance(x, int):
            self.said = x
        elif isinstance(x, str):
            self.whole()
            self.rel, self.name, self.n = x, _new_file(), self.n + 1
            self.w = crypto.StreamWriter(os.path.join(self.dest, self.name))
        else:
            self.w.write(x)
            self.size += len(x)

    def whole(self):
        if self.w is not None:
            w, self.w = self.w, None
            w.close()
            self.out.append({"f": self.name, "p": self.rel, "n": w.size})

    def __enter__(self):
        return self

    def __exit__(self, kind, e, _):
        if kind is None:
            try:
                return self.whole()
            except OSError as x:
                e = x
        if self.w is not None:
            try:
                self.w.abort()
            except OSError as x:   # a full disk refuses what the file still held, too: said, whatever stopped the zip
                kind, e = None, x
        # what it holds is written into the data folder, sealed (finish removes any of it)
        if isinstance(e, OSError) and e.errno == errno.ENOSPC:
            if config.PHONE:   # how much it needs in all, nobody knows yet: more than what was free
                raise UploadError(PHONE_FULL_SAID.format(_size(self.size + shutil.disk_usage(self.dest).free)), 507) from None
            raise UploadError("There isn't room in the data folder to unpack this upload. Nothing was saved: free "
                              "some space there, then finish the upload again.", 507) from None
        if kind is None:
            raise e


def _unzip_apart(span, zname, prefix, files_left, bytes_left, arriving):
    """(phone mode) The zip in span unpacked by the phone app's reader (unpacking) into arriving. What it says is checked
    here as it comes: how many files, first and once, no more than are left, and then as many as that; each path as
    clean_path leaves it, under the zip's own folder; each file's size and all of them together, and that no zip of this
    size unpacks to so much. (Two of one name are finish's to refuse, as in any upload.) UploadError in words for whatever
    ends it."""
    from . import sandbox
    file_most, ratio = max_file(), config.setting("UPLOAD_MAX_ZIP_RATIO")

    def heard(x):
        if isinstance(x, bytes):
            most = min(bytes_left, ratio * span.size + arriving.said * common.RATIO_FROM) if arriving.w else 0
            ok = arriving.w and arriving.w.size + len(x) <= file_most and arriving.size + len(x) <= most
        elif isinstance(x, str):
            try:
                ok = arriving.said is not None and arriving.n < arriving.said and x.startswith(prefix) and clean_path(x) == x
            except (UploadError, ValueError):   # (ValueError: a lone surrogate, which no path on disk has)
                ok = False
        else:
            ok = type(x) is int and arriving.said is None and 0 <= x <= files_left
        if not ok:
            raise sandbox.Refused()
        arriving.take(x)
    try:   # (a path is at most 1,024 characters)
        said = sandbox.run("server.uploads:unpacking", span, zname, prefix, files_left, bytes_left, on_message=heard,
                           most=bytes_left + files_left * 8192 + 1024)
        if isinstance(said, list) and len(said) == 2 and isinstance(said[0], str) and said[1] in (400, 413):
            raise UploadError(sandbox.told(said[0]), said[1])
        if said is not None or arriving.n != arriving.said:
            raise sandbox.Refused()
    except sandbox.NoReader as e:
        raise UploadError(str(e), 503) from e
    except sandbox.Stopped as e:
        raise UploadError(str(e), 409) from e
    except ValueError as e:   # (Refused among them)
        raise UploadError(str(e), 422) from e
    except sandbox.Crashed as e:
        raise UploadError(_named(zname) + HALF_SAID, 422) from e


def unpacking(send, file, zname, prefix, files_left, bytes_left):
    """In the phone app's reader: what _unpacked gives, sent on as it comes. None, or [an UploadError's words, its status]."""
    try:
        for x in _unpacked(file, zname, prefix, files_left, bytes_left):
            send(x)
    except UploadError as e:
        return [str(e), e.status]


def finish(db, pid, upload_id, unzip=True):
    """No more files: unpack each zip that was sent (into a folder named after it, or at the top when it is the
    only file), check the whole, and set the state to "ready". Returns {"files", "bytes"}. On a refusal nothing
    unpacked is kept and the upload stays as it was, receiving (discard it, or send something else)."""
    _receiving(db, pid, upload_id)
    pending = _pending(db, upload_id)
    if not pending:
        raise UploadError("Nothing was uploaded.")
    dest = folder(pid, upload_id)
    zips = []
    for e in pending:
        if unzip and e["p"].lower().endswith(".zip"):
            if _is_zip(os.path.join(dest, e["f"])):
                zips.append(e)
            elif e["n"]:   # (#1503) not an empty file (said to be empty, below): refused before anything is read
                raise UploadError(f"{_named(e['p'])} isn't a zip file, or it's damaged: it can't be unpacked. Download it again, "
                                  "or upload the files that were in it.")
    zipped = {e["f"] for e in zips}
    unpacked = []
    try:
        kept = [e for e in pending if e["f"] not in zipped]
        files_left = config.setting("UPLOAD_MAX_FILES") - len(kept)
        bytes_left = max_total() - sum(e["n"] for e in kept)
        for z in zips:
            prefix = "" if len(pending) == 1 else z["p"][:-4] + "/"
            before = len(unpacked)
            bytes_left = _unzip(upload_id, dest, z, prefix, files_left, bytes_left, unpacked)
            for e in unpacked[before:]:
                e["z"] = z["p"]   # (#1671) the zip it came from: what the person chose (zip_names)
            files_left -= len(unpacked) - before
        with dbm.step(db):
            _receiving(db, pid, upload_id)
            final = [e for e in _pending(db, upload_id) if e["f"] not in zipped] + unpacked   # files sent meanwhile too
            if len(final) > config.setting("UPLOAD_MAX_FILES"):
                raise UploadError(f"An upload can hold at most {config.setting('UPLOAD_MAX_FILES')} files.", 413)
            total = sum(e["n"] for e in final)
            if not total:   # (#1437) nothing but empty files (or zips that held none): said so, before any importer looks
                sent = [e["p"] for e in final] or [z["p"] for z in zips]
                raise UploadError(empty(sent[0]) if len(sent) == 1 else "These files are empty: there's nothing in them to read.")
            if total > max_total():
                raise too_big(False)
            if (clash := _conflict([e["p"] for e in final])):
                raise UploadError(f"{_named(clash)} clashes with another file in this upload (the same name, or a file "
                                  "named like a folder).", 409)
            db.execute("UPDATE uploads SET state='ready', files=?, bytes=?, manifest=? WHERE id=?",
                       (len(final), total, crypto.enc(json.dumps(final, separators=(",", ":"))), upload_id))
            db.execute("DELETE FROM upload_files WHERE upload_id=?", (upload_id,))
    except BaseException:
        for e in unpacked:
            _remove(os.path.join(dest, e["f"]))
        raise
    for f in zipped:   # the zips themselves: what they held is kept instead
        _remove(os.path.join(dest, f))
    return {"files": len(final), "bytes": total}


def ready_in(db, pid, upload_id):
    """(documents 2, #1400) finish's last part in the caller's transaction (dbm.transaction): a receiving upload made
    ready, its manifest the files it holds as they were sent (no zip unpacked, nothing else checked), so it's ready
    only if what the caller saves with it is. UploadError when it isn't receiving or holds nothing."""
    assert db.in_transaction, "uploads.ready_in must run inside a transaction"
    _receiving(db, pid, upload_id)
    final = _pending(db, upload_id)
    if not final:
        raise UploadError("Nothing was uploaded.")
    db.execute("UPDATE uploads SET state='ready', files=?, bytes=?, manifest=? WHERE id=?",
               (len(final), sum(e["n"] for e in final), crypto.enc(json.dumps(final, separators=(",", ":"))), upload_id))
    db.execute("DELETE FROM upload_files WHERE upload_id=?", (upload_id,))


# ---------------------------------------------------------------- reading

def manifest(db, pid, upload_id):
    """The relative paths of the upload's files."""
    return [e["p"] for e in _entries(db, pid, upload_id)[1]]


def ready_entries(db, pid, upload_id):
    """A ready upload's manifest, read once: [{"p": relpath, "f": its sealed file's name in folder(), "n": bytes}];
    [] unless it's ready."""
    r, entries = _entries(db, pid, upload_id)
    return entries if r["state"] == "ready" else []


def zip_names(db, pid, upload_id):
    """(#1671) {relpath: the zip it was unpacked from} of the upload's files; none for loose files, nor for an upload
    finished before this was noted."""
    return {e["p"]: e["z"] for e in ready_entries(db, pid, upload_id) if "z" in e}


def picked_files(db, pid, upload_id):
    """{the name of each file of a ready upload as the person picked it, in that order: the names of what's of it}: a zip's own, with
    what was in it."""
    out = {}
    for e in ready_entries(db, pid, upload_id):
        out.setdefault(e.get("z") or e["p"], set()).add(e["p"])
    return out


@contextlib.contextmanager
def open_plain(db, pid, upload_id):
    """Decrypted copies of a ready upload's files in a private temporary folder (mode 700, under
    tempfile.gettempdir(): in Docker, the container's tmpfs /tmp), as {relpath: absolute path}. The folder is
    removed when the block ends, also on an error. What is stored stays encrypted. In phone mode: as {relative path:
    handed.Handed}, spans of one open file without a name (plain_spans), as the phone app's reader opens no path; what's
    read in the block is this upload's, for a stop (sandbox.named)."""
    from . import sandbox
    r, entries = _entries(db, pid, upload_id)
    if r["state"] != "ready":
        raise UploadError("This upload isn't finished." if r["state"] == "receiving" else "This upload was discarded.", 409)
    src = folder(pid, upload_id)
    # room for it first (#592): the TrueNAS app's /tmp is a tmpfs sized from its memory limit, and an upload that
    # doesn't fit is refused saying so, rather than failing part way with a disk-full error
    need = sum(e.get("n") or _size_of(os.path.join(src, e["f"])) for e in entries)
    free = shutil.disk_usage(tempfile.gettempdir()).free
    if need > free:
        raise UploadError(no_room(need, free), 507)
    if config.PHONE:
        with sandbox.named(("upload", upload_id)), contextlib.ExitStack() as stack:
            try:
                spans = stack.enter_context(plain_spans([(e["p"], os.path.join(src, e["f"])) for e in entries]))
            except OSError as x:
                if x.errno != errno.ENOSPC:
                    raise
                raise UploadError(no_room(need, free), 507) from None
            yield {span.name: span for span in spans}
        return
    with plain_folder("sanguity-upload-") as tmp:
        root, files = os.path.realpath(tmp), {}
        for e in entries:
            target = os.path.join(tmp, *clean_path(e["p"]).split("/"))
            if not os.path.realpath(target).startswith(root + os.sep):
                raise UploadError(f"{e['p']} would be outside the upload's folder.")
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            try:
                crypto.decrypt_to(os.path.join(src, e["f"]), target)
            except OSError as x:
                if x.errno != errno.ENOSPC:
                    raise
                raise UploadError(no_room(need, free), 507) from None   # (another import filling it at the same time)
            files[e["p"]] = target
        yield files


@contextlib.contextmanager
def plain_spans(files):
    """(phone mode) The plaintext of sealed files, [(name, sealed file)], as a list of handed.Handed: spans of one
    temporary file whose name is gone before anything is written to it (sandbox.nameless)."""
    from . import sandbox
    with sandbox.nameless() as (f, fd):
        spans, at = [], 0
        for name, path in files:
            for piece in crypto.iter_file(path):
                f.write(piece)
            spans.append(handed.Handed(fd, at, f.tell() - at, name))
            at = f.tell()
        f.close()
        yield spans


# plain_folder's: open_plain's, _unzip's, sync's, and server.manage import-apple-health's
PLAIN = ("sanguity-upload-", "sanguity-unzip-", "sanguity-sync-", "sanguity-apple-health-")


@contextlib.contextmanager
def plain_folder(prefix):
    """A private temporary folder (mode 700, under tempfile.gettempdir()) for decrypted copies, removed when the block
    ends, also on an error. Held as in use until then (a shared lock on it), so another process of the app's user
    starting (sweep_plain) leaves it alone; a hard stop lets it go, and the next start removes it (#1537). Made under a
    name the sweep doesn't look for, and given prefix's only once held, so a start never finds it in between."""
    tmp, fd = tempfile.mkdtemp(prefix="." + prefix), None
    try:
        if fcntl:
            fd = os.open(tmp, os.O_RDONLY | os.O_DIRECTORY)
            fcntl.flock(fd, fcntl.LOCK_SH)
        named = os.path.join(os.path.dirname(tmp), os.path.basename(tmp)[1:])
        os.rename(tmp, named)
        tmp = named
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if fd is not None:
            os.close(fd)


def sweep_plain():
    """At start-up, before jobs and syncs start (#1537): the folders of decrypted copies (plain_folder) a hard stop (out
    of memory, a power cut) left in tempfile.gettempdir(), health records in plain text. In Docker that is a tmpfs a
    restart empties; elsewhere it stays on disk. Only the app's own user's folders, never through a symbolic link, and
    never one a process holds as in use. Returns how many went."""
    if not fcntl:
        return 0
    n = 0
    try:
        with os.scandir(tempfile.gettempdir()) as it:
            found = [e for e in it if e.name.startswith(PLAIN)]
    except OSError:
        return 0
    for e in found:
        try:
            st = e.stat(follow_symlinks=False)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
                continue
            fd = os.open(e.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            if os.path.samestat(st, os.fstat(fd)):   # the same folder still
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # BlockingIOError while in use: left alone
                shutil.rmtree(e.path, ignore_errors=True)   # (never follows a link inside it)
                n += not os.path.lexists(e.path)
        except OSError:
            pass
        finally:
            os.close(fd)
    return n


def _size_of(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def no_room(need, free):
    """Why an upload couldn't be read (#592): no room for its decrypted copy in the app's temporary folder."""
    if config.PHONE:
        return (f"There isn't enough space on this phone to read this: it needs about {_size(need)} free, and there's "
                f"{_size(free)}. Nothing was saved. Free some space, then add it again.")
    return (f"There isn't room to read this upload: it needs about {_size(need)} of temporary space, and the app's "
            f"temporary folder ({tempfile.gettempdir()}) has {_size(free)} free. Nothing was saved. In the TrueNAS app, "
            "raise Sanguity's memory limit (its temporary folder is half of it); elsewhere, give the app's /tmp more room "
            "(the README's Uploading records in the app says how).")


# one file of a profile's written again at a time (rewrite), each profile's on its own (#1186): with one lock for all,
# a file crafted to take the child's whole time held every other account's upload behind it for 10 minutes
_rewriting, _rewriting_lock = {}, threading.Lock()


def _rewrite_lock(pid):
    with _rewriting_lock:
        return _rewriting.setdefault(int(pid), threading.Lock())


def account_rewrites(uid):
    """Held around an account's rewrites (routes_uploads.finish_upload, #1186): one child at a time per account,
    however many profiles it has, as each may use its whole memory and time limit; other accounts' don't wait."""
    with _rewriting_lock:
        return _rewriting.setdefault(("account", int(uid)), threading.Lock())


def account_handouts(uid):
    """Held around an account's hand-outs (export.stream -> cycle_tracking.handed_out, #1186): one hand-out child at
    a time per account, on a lock of its own, so a download read slowly (or paused) never holds up that account's
    upload finishes, which take account_rewrites: at most one rewrite child and one hand-out child per account."""
    with _rewriting_lock:
        return _rewriting.setdefault(("handouts", int(uid)), threading.Lock())


def rewrite(db, pid, upload_id, rel, target, *args):
    """One of a ready upload's files written again through the function named by target ("package.module:name"),
    fn(pieces, write, *args) -> how many things it left out (#555: an Apple Health export without its cycle records):
    the file's plaintext a piece at a time in, sealed out; with nothing left out, the file is left as it was. fn runs
    in a child process (sandbox, #1186: rewritten), with its memory and time limit, since what it reads is a person's
    file. The new copy takes the old one's name (os.replace: a reader already reading it reads it as it was), and the
    manifest its size. Returns fn's count; fn's ValueError, or the child refused (sandbox.Refused), leaves it as it
    was; a file the child couldn't read or write the copy of (no room) is RewriteFailed, an OSError, left as it was."""
    with _rewrite_lock(pid):
        r, entries = _entries(db, pid, upload_id)
        e = next((x for x in entries if x["p"] == rel), None) if r["state"] == "ready" else None
        if e is None:
            return 0
        n, size = rewrite_file(os.path.join(folder(pid, upload_id), e["f"]), target, *args)
        if not n:
            return 0
        with dbm.step(db):
            r = _row(db, pid, upload_id)
            if r["state"] == "ready" and r["manifest"]:
                now = json.loads(crypto.dec(r["manifest"]))
                for x in now:
                    if x["f"] == e["f"]:
                        x["n"] = size
                db.execute("UPDATE uploads SET manifest=?, bytes=? WHERE id=?",
                           (crypto.enc(json.dumps(now, separators=(",", ":"))), sum(x["n"] for x in now), upload_id))
        return n


def rewrite_file(path, target, *args):
    """(rewrite) A sealed file written again through target's fn in a child process, the new copy taking its name:
    (fn's count, the new copy's size). Also a file a restore set aside (cycle_tracking._drop_aside, #1591), which no
    upload row names; the caller holds _rewrite_lock. In phone mode the phone app's reader reads it (rewriting); one that
    couldn't, or was stopped, is a RewriteFailed too, never fn's own refusal."""
    from . import sandbox
    new = path + ".rewrite.tmp"   # (".tmp": the at-rest walk and backups leave it out)
    try:
        if config.PHONE:
            return _rewritten_apart(path, new, target, args)
        n, size = sandbox.run("server.uploads:rewritten", crypto.keyring.path, path, new, target, args)
        if n is None:   # the file couldn't be read or its copy written (no room): said, not passed over (#1205)
            raise RewriteFailed(size)
        if n:
            os.replace(new, path)
    finally:
        for p in (new, new + ".tmp"):   # what a child stopped part-way left
            with contextlib.suppress(FileNotFoundError):
                os.remove(p)
    return n, size


def _rewritten_apart(path, new, target, args):
    """(phone mode) rewrite_file's: the bytes that come back sealed to new here, never more of them than there were."""
    from . import sandbox

    def heard(x):
        if not isinstance(x, bytes):
            raise sandbox.Refused()
        w.write(x)
    with plain_spans([("file", path)]) as (span,):
        w = crypto.StreamWriter(new)
        try:
            n = sandbox.run("server.uploads:rewriting", span, target, args, on_message=heard, most=span.size)
            if n is None:
                raise RewriteFailed("Unreadable")
            if type(n) is not int or n < 0:
                raise sandbox.Refused()
        except BaseException as e:
            w.abort()
            if isinstance(e, (sandbox.NoReader, sandbox.Stopped)):
                raise RewriteFailed(type(e).__name__) from e
            raise
    if not n:
        w.abort()
        return 0, 0
    w.close()
    os.replace(new, path)
    return n, w.size


class RewriteFailed(OSError):
    """(rewrite) In the child, the file couldn't be read or its copy written (the key, or the disk: most often no room
    for the copy). child_type: the exception's type there, as cycle_tracking.NotRewritten names it (#1205)."""

    def __init__(self, child_type):
        name, _, full = str(child_type).partition(" ")   # (rewritten's: "OSError full" with no space for the copy)
        super().__init__(f"The file couldn't be read or written again ({name}).")
        self.child_type, self.full = name, bool(full)


def rewritten(send, key_file, path, new, target, args):
    """In rewrite's child: path's plaintext through target's fn(pieces, write, *args), sealed to new (with nothing
    left out, nothing is written). Returns (fn's count, the new copy's size), or (None, the exception's type) when the
    file can't be read or its copy written (the key, or the disk), which rewrite raises as RewriteFailed: not a
    ValueError, which is fn's own refusal (the file left as it came), so a failure isn't passed over (#1205)."""
    import importlib
    if crypto.keyring.path != key_file:
        crypto.keyring = crypto.Keyring(key_file)
    module, name = target.split(":")
    fn = getattr(importlib.import_module(module), name)
    try:
        w = crypto.StreamWriter(new)
        try:
            n = fn(crypto.iter_file(path), w.write, *args)
        except BaseException:
            w.abort()
            raise
        if not n:
            w.abort()
            return 0, 0
        w.close()
    except (crypto.KeyError_, OSError) as e:
        full = getattr(e, "errno", None) in (errno.ENOSPC, errno.EDQUOT)
        return None, type(e).__name__ + (" full" if full else "")
    return n, w.size


def _pieces_through(file, target):
    """(target's fn, a handed file's bytes a piece at a time), for rewriting and handing."""
    import importlib
    module, name = target.split(":")
    f = file.open()
    return getattr(importlib.import_module(module), name), iter(lambda: f.read(crypto.CHUNK), b"")


def rewriting(send, file, target, args):
    """In the phone app's reader: a file through target's fn(pieces, write, *args), each piece written sent on. Returns fn's
    count, or None when the file can't be read (rewritten's reason for that)."""
    fn, pieces = _pieces_through(file, target)
    try:
        return fn(pieces, send, *args)
    except handed.Unreadable:
        return None


def handing(send, file, target, args):
    """In the phone app's reader: a file through target's fn(pieces, *args), each piece it gives sent on. Returns whether
    all of the file could be read."""
    fn, pieces = _pieces_through(file, target)
    try:
        for piece in fn(pieces, *args):
            if piece:
                send(bytes(piece))
        return True
    except handed.Unreadable:
        return False


# bytes of the sealed file a second: the slowest reader an export still waits for. A hand-out's child runs while
# its download is read (paced by the queue), so its time grows with the file: SECONDS, and a second for each of these
HANDING_RATE = 100 * 1024


def handed_on(path, target, *args, lock=None):
    """A sealed file's plaintext through the function named by target ("package.module:name"), fn(pieces, *args) ->
    its pieces, handed on here a piece at a time (Export everything's, #1205): fn runs in a child process (sandbox,
    #1186: handing_on), as rewrite's does, since what it reads is a person's file, so whatever the file holds takes the
    child's memory and time, not the server's. fn's ValueError, or the child refused (sandbox.Refused: past its memory,
    or its time: sandbox.SECONDS and a second for each HANDING_RATE bytes of the file, as it runs while the download
    is read), ends it with a ValueError once what came before is handed on. lock: held while the child runs
    (account_handouts: one hand-out child at a time per account, beside its one rewrite child). A thread of its
    own starts the child and stays with it (the child dies with the thread that started it, and each piece here may be
    asked for by another); closed early, the child is stopped at its next piece, or its time limit."""
    from . import sandbox
    pieces, closed = queue.Queue(8), threading.Event()

    def put(x):
        while not closed.is_set():
            try:
                return pieces.put(x, timeout=0.2)
            except queue.Full:
                continue
        raise sandbox.Refused()   # nobody reads any more: run() stops the child

    def work():
        end = None
        try:
            with lock or contextlib.nullcontext():
                if not closed.is_set():
                    seconds = sandbox.SECONDS + os.path.getsize(path) // HANDING_RATE
                    if config.PHONE:
                        _handed_apart(path, target, args, seconds, put)
                    else:
                        sandbox.run("server.uploads:handing_on", crypto.keyring.path, path, target, args,
                                    seconds=seconds, on_message=put)
        except BaseException as e:   # noqa: BLE001  handed to whoever reads the pieces
            end = e
        with contextlib.suppress(sandbox.Refused):
            put((end,))

    threading.Thread(target=work, name="sanguity-handing-on", daemon=True).start()
    try:
        while True:
            x = pieces.get()
            if isinstance(x, tuple):
                if x[0] is not None:
                    raise x[0]
                return
            yield x
    finally:
        closed.set()


def _handed_apart(path, target, args, seconds, put):
    """(phone mode) handed_on's: through the phone app's reader (handing), never more bytes than the file has."""
    from . import sandbox

    def heard(x):
        if not isinstance(x, bytes):
            raise sandbox.Refused()
        put(x)
    with plain_spans([("file", path)]) as (span,):
        if sandbox.run("server.uploads:handing", span, target, args, seconds=seconds, on_message=heard, most=span.size) is not True:
            raise OSError("The file couldn't be read.")


def handing_on(send, key_file, path, target, args):
    """In handed_on's child: path's plaintext through target's fn(pieces, *args), each piece it gives sent on. Returns
    how many were."""
    import importlib
    if crypto.keyring.path != key_file:
        crypto.keyring = crypto.Keyring(key_file)
    module, name = target.split(":")
    n = 0
    for piece in getattr(importlib.import_module(module), name)(crypto.iter_file(path), *args):
        if piece:
            send(bytes(piece))
            n += 1
    return n


def stored_files(db, pid):
    """Every ready upload's files as stored: [(upload_id, relpath, sealed file)], for Export everything."""
    out = []
    for r in db.execute("SELECT id, manifest FROM uploads WHERE profile_id=? AND state='ready' ORDER BY id", (pid,)):
        for e in json.loads(crypto.dec(r["manifest"])) if r["manifest"] else []:
            out.append((r["id"], e["p"], os.path.join(folder(pid, r["id"]), e["f"])))
    return out


# ---------------------------------------------------------------- discarding and tidying up

def _rmtree(path):
    """Remove a folder: renamed aside first, so a half-removed one is never mistaken for a live upload."""
    if not os.path.isdir(path):
        return
    aside = os.path.join(os.path.dirname(path), f".discarding-{os.path.basename(path)}-{secrets.token_hex(4)}")
    try:
        os.replace(path, aside)
    except OSError:
        aside = path
    shutil.rmtree(aside, ignore_errors=True)


def in_use(db, pid, upload_id):
    """(#1057) Why the upload can't be removed by a person, or None: a saved record's document is stored in it, or an
    import job uses it (queued, being read or waiting in review). The server's own rule; the page's is only a hint."""
    if db.execute("""SELECT 1 FROM jobs WHERE upload_id=? AND profile_id=? AND state IN ('queued', 'running', 'preview')
                     LIMIT 1""", (upload_id, pid)).fetchone():
        return "An import is reading this upload, or waiting in review: cancel it first."
    root = os.path.realpath(folder(pid, upload_id))
    for d in db.execute("SELECT path FROM documents WHERE profile_id=? AND path IS NOT NULL", (pid,)):
        if os.path.realpath(crypto.dec(d["path"])).startswith(root + os.sep):
            return "A saved record's document is stored in this upload: remove the record first."
    return None


def discard(db, pid, upload_id, asked=False):
    """Remove an upload's files. The row stays, as "discarded", with its counts. asked: a person's Remove (the API),
    refused (409, in_use) while a saved record's document or an import job uses it, checked under the write lock."""
    _row(db, pid, upload_id)
    with dbm.step(db):
        if asked and (why := in_use(db, pid, upload_id)):
            raise UploadError(why, 409)
        db.execute("UPDATE uploads SET state='discarded', manifest=NULL WHERE id=?", (upload_id,))
        db.execute("DELETE FROM upload_files WHERE upload_id=?", (upload_id,))
    _rmtree(folder(pid, upload_id))


def head(db, pid, upload_id, rel, n=64):
    """The first n bytes of one of a ready upload's files, decrypted; b"" when it has no such file."""
    r, entries = _entries(db, pid, upload_id)
    e = next((x for x in entries if x["p"] == rel), None) if r["state"] == "ready" else None
    for piece in crypto.iter_file(os.path.join(folder(pid, upload_id), e["f"])) if e else ():
        return piece[:n]
    return b""


def drop_files(db, pid, upload_id, rels):
    """Take files out of a ready upload (#918: what an export brought that its profile doesn't import): out of its
    manifest and counts first, then their sealed files removed. Returns how many went."""
    rels = set(rels)
    if not rels:
        return 0
    with dbm.step(db):
        r = _row(db, pid, upload_id)
        entries = json.loads(crypto.dec(r["manifest"])) if r["state"] == "ready" and r["manifest"] else []
        gone = [e for e in entries if e["p"] in rels]
        if not gone:
            return 0
        kept = [e for e in entries if e["p"] not in rels]
        db.execute("UPDATE uploads SET files=?, bytes=?, manifest=? WHERE id=?",
                   (len(kept), sum(e["n"] for e in kept), crypto.enc(json.dumps(kept, separators=(",", ":"))), upload_id))
    for e in gone:
        _remove(os.path.join(folder(pid, upload_id), e["f"]))
    return len(gone)


def take_out(db, pid, upload_id, rels=None):
    """(#1164) drop_files, and discard once no file is left, in the caller's transaction (dbm.transaction): the rows
    change with what it commits (a payments file's save: out of Export everything as the job is done, never after), and
    the sealed files are removed once it has committed (dbm.after_commit), never if it rolls back. rels None: all of it,
    discarded (#1826: a job ended without an import, in the transaction that ends it). Only a ready upload."""
    r = _row(db, pid, upload_id)
    if r["state"] != "ready":
        return
    entries = json.loads(crypto.dec(r["manifest"])) if r["manifest"] else []
    rels = {e["p"] for e in entries} if rels is None else set(rels)
    gone, kept = [e for e in entries if e["p"] in rels], [e for e in entries if e["p"] not in rels]
    where = folder(pid, upload_id)
    if not kept:
        db.execute("UPDATE uploads SET state='discarded', manifest=NULL WHERE id=?", (upload_id,))
        db.execute("DELETE FROM upload_files WHERE upload_id=?", (upload_id,))
        dbm.after_commit(db, lambda: _rmtree(where))
    elif gone:
        db.execute("UPDATE uploads SET files=?, bytes=?, manifest=? WHERE id=?",
                   (len(kept), sum(e["n"] for e in kept), crypto.enc(json.dumps(kept, separators=(",", ":"))), upload_id))
        dbm.after_commit(db, lambda: [_remove(os.path.join(where, e["f"])) for e in gone])


def kept_from_before(db, upload_id):
    """Whether a saved payments import of a version that kept its file with it (0.3.7) is held to this upload: its job's
    summary doesn't name its files, as each save since does (jobs._save), which deletes them."""
    from . import importers
    choosing = importers.chooses()

    def names(summary):   # (one that can't be read doesn't say so: kept)
        try:
            return "files" in (json.loads(crypto.dec(summary)) if summary else {})
        except (crypto.KeyError_, ValueError, TypeError):
            return False
    return any(not names(r["summary"]) for r in db.execute(
        f"""SELECT summary FROM jobs WHERE upload_id=? AND state='done' AND import_id IS NOT NULL
            AND importer IN ({",".join("?" * len(choosing)) or "''"})""", (upload_id, *choosing)))


def orphaned(db, now=None):
    """The ready uploads nothing holds any more (#547), by id: read by an import job once, and now used by none
    (queued, being read, in review, or saved as an import; jobs.py), with no document stored in them; and those that
    no job ever read, with no document stored in them, a day on (#933): a file attached to a record typed in that was
    never saved, or an upload whose import was never started, whether or not its account is still there (#944). One
    put back from an export (put_back) is kept, as is a typed-in record's file once it's saved (its document). The
    files an upload's read set aside (jobs.aside, #1863) are kept while that job is queued, being read or in review, so
    a review left open over a day still offers them; once it's saved, failed or cancelled, an aside upload nothing was
    added from is swept a day on. A payments file an earlier version kept with its import is kept (kept_from_before).
    None of a profile with a document whose path can't be read: it may be stored in any of them. None at all while the
    uploads', documents' or jobs' table isn't sound (profiles.tables_sound)."""
    now = now or dbm.now()
    from . import importers   # (#1164) a payments file chosen from isn't held by its saved import: its file is deleted at the save
    choosing = importers.chooses()
    rows = db.execute("""SELECT u.id, u.profile_id FROM uploads u WHERE u.state='ready'
                         AND (EXISTS(SELECT 1 FROM jobs j WHERE j.upload_id=u.id)
                              OR u.put_back=0 AND u.created < ?)
                         AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.upload_id=u.id AND (j.state IN ('queued', 'running', 'preview')
                                        OR j.state='done' AND j.import_id IS NOT NULL
                                           AND IFNULL(j.importer, '') NOT IN (%s)))
                         AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.aside=u.id AND j.state IN ('queued', 'running', 'preview'))""" % (",".join("?" * len(choosing)) or "''"),
                        (now - STALE, *choosing)).fetchall()
    docs, out = {}, []
    for r in rows:
        if r["profile_id"] not in docs:
            try:
                docs[r["profile_id"]] = [os.path.realpath(crypto.dec(d["path"]))
                                         for d in db.execute("SELECT path FROM documents WHERE profile_id=?", (r["profile_id"],)) if d["path"]]
            except (crypto.KeyError_, ValueError) as e:
                docs[r["profile_id"]] = None
                from . import phone
                phone.passed_over(type(e).__name__)
        if docs[r["profile_id"]] is None:
            continue
        root = os.path.realpath(folder(r["profile_id"], r["id"]))
        if not any(p.startswith(root + os.sep) for p in docs[r["profile_id"]]) and not kept_from_before(db, r["id"]):
            out.append(r["id"])
    from . import profiles
    if out and not profiles.tables_sound(db, "uploads", "documents", "jobs"):
        return []
    return out


def sweep_stale(db, now=None):
    """Remove the uploads still receiving after a day (abandoned: the tab closed, the connection dropped), their files
    as they were sent with them. At start-up (cleanup) and hourly while the app runs (backup_jobs.sweep_replaced,
    #1239.6: an Apple Health export's sexual activity and cycle records were kept as sent until the next start).
    Each row goes under the write lock first, so a file arriving for it then is refused, not kept. A day is counted
    from when the upload was started (created), not from its last file: one still being sent a day after it started is
    cut off by the hourly sweep, and the person starts it again. Returns how many."""
    now = now or dbm.now()
    n = 0
    for r in db.execute("SELECT id, profile_id FROM uploads WHERE state='receiving' AND created < ?", (now - STALE,)).fetchall():
        with dbm.transaction(db):
            gone = db.execute("DELETE FROM uploads WHERE id=? AND state='receiving'", (r["id"],)).rowcount
        if gone:
            _rmtree(folder(r["profile_id"], r["id"]))
            n += 1
    return n


def cleanup(db, now=None):
    """At start-up: remove uploads still receiving after a day (abandoned), uploads nothing holds (orphaned: an
    import's no job holds, one no job read a day on), any upload folder that no live upload owns (a discarded one,
    or one left by a crash), and in a live one's folder the sealed .tmp a stop left half written (#940: a file being
    received, or written again by rewrite, before it took its name). Returns how many uploads still receiving were
    removed. Only the first is safe while the app runs (sweep_stale, hourly too): the rest assumes nothing writes. No
    folder goes for being no live upload's while the uploads' table isn't sound (profiles.tables_sound)."""
    now = now or dbm.now()
    if config.PHONE:   # first: what a stop left of files being added
        from . import phone_add
        phone_add.sweep(db)
    stale = sweep_stale(db, now)
    from . import phone
    for r in phone.clean_up(lambda: orphaned(db, now)) or ():   # one that can't be told leaves the rest below to do
        db.execute("UPDATE uploads SET state='discarded', manifest=NULL WHERE id=?", (r,))
        db.execute("DELETE FROM upload_files WHERE upload_id=?", (r,))
    live = {(r["profile_id"], r["id"]) for r in db.execute("SELECT id, profile_id FROM uploads WHERE state != 'discarded'")}
    base, unowned = os.path.join(config.DATA_DIR, "profiles"), []
    for p in os.listdir(base) if os.path.isdir(base) else ():
        up = os.path.join(base, p, "uploads")
        if not p.isdigit() or not os.path.isdir(up):
            continue
        for u in os.listdir(up):
            if u.startswith(".discarding-"):
                shutil.rmtree(os.path.join(up, u), ignore_errors=True)
            elif not (u.isdigit() and (int(p), int(u)) in live):
                unowned.append(os.path.join(up, u))
            elif os.path.isdir(d := os.path.join(up, u)):
                for n in os.listdir(d):   # (nothing writes at start-up: jobs and syncs start after)
                    if n.endswith(".tmp"):
                        _remove(os.path.join(d, n))
    from . import profiles
    if unowned and profiles.tables_sound(db, "uploads"):
        for d in unowned:
            _rmtree(d)
    return stale
