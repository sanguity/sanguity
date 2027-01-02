"""Loading records into a profile, and what a profile keeps on disk: the documents its records link to (its
settings are in the database since schema version 18, settings.py).

A profile's records are rows in the database (records.py), each belonging to the import that brought it in. A
data.json (what build.py, the demo and "Export everything" write) is loaded as one import: the setup build into
the profiles linked to it, replacing the build's previous import; anything else with server.manage import,
replacing the profile's records. They are reached only through the API, after a role check. Each document link
is replaced by a random document id; the id maps to a file under the records folder, the build folder or the
profile's own folder, and nothing else on disk can be reached.

Before schema version 10 a profile's records were profiles/<id>/data.json; migrate_files loads such a file into
the tables at start-up, then deletes it (#934).
"""
import contextlib, functools, json, logging, os, secrets, shutil, sqlite3, threading
from urllib.parse import quote

from . import activity, bidi, config, crypto, db as dbm, edits, milestones, nesting, records, settings

log = logging.getLogger("sanguity.profiles")   # (#1065) where it failed, never the message (main.QuietTracebacks)
_lock = threading.Lock()
_failed = {}   # profile id -> (build mtime, why): a build that couldn't be loaded, so it isn't retried on every request
_said = set()   # the tables tables_sound has logged since the start (check_folders)


def profile_dir(pid):
    return os.path.join(config.DATA_DIR, "profiles", str(int(pid)))


def data_path(pid):
    """Where a profile's records were kept before schema version 10 (see migrate_files)."""
    return os.path.join(profile_dir(pid), "data.json")


def _now(f, *args):
    return f(*args)


def one_look():
    """What to ask the disk through (the functions' ask) while many paths are looked at for one answer: each question once,
    the folders' among them. Never kept for another answer: what opens a file asks anew."""
    return functools.cache(_now)


def _inside(path, root, ask=_now):
    root = ask(os.path.realpath, root)
    path = ask(os.path.realpath, path)
    return path == root or path.startswith(root + os.sep)


HTML_DOCS = ("html", "htm")
# the types of document the app shows, and what each is served as
DOC_TYPES = {"pdf": "application/pdf", "html": "text/html; charset=utf-8", "htm": "text/html; charset=utf-8",
             "txt": "text/plain; charset=utf-8", "xml": "text/plain; charset=utf-8", "jpg": "image/jpeg",
             "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "tif": "image/tiff", "tiff": "image/tiff"}
# what an HTML record may load from its own folder: pictures and stylesheets, nothing that runs
PART_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
              "webp": "image/webp", "bmp": "image/bmp", "css": "text/css; charset=utf-8"}


OUTSIDE = "documents.outside"   # meta, sealed: [[profile, path]] of the documents' files outside those places that this
# install loaded from a folder (server.manage import DIR). This install's own list: a restore keeps today's, never the
# backup's. A listed file opens for its own profile alone
ASIDE = OUTSIDE + "_unread"   # meta, plain: the list's values that couldn't be read when a new one was written, sealed
# the data folder's folders that are the install's own, and the beginnings of the names of others
OWN_FOLDERS = ("profiles", "updater", "web")
OWN_PREFIXES = ("before-restore-", "watch-restored-")
OWN_PLACE = ("Some of its documents are among Sanguity's own files (the data folder itself, the folder of its key or of the "
             "phone and watch files, its backups), so they wouldn't open. Copy the export into a folder of its own and import "
             "that")


def _real(path, ask=_now):
    return ask(os.path.realpath, path).casefold()


@functools.lru_cache(maxsize=4)
def _own_places(data, database, key, code, backups, keys, watch, store, settings_file, stat):
    """(files, folders where every file directly in them is the install's own, folders where one directly in them is unless
    it's a document by its type, folders with all in them the install's own), as real paths, letter case aside; kept while
    the config values and the settings file (stat) are the same."""
    from . import backup, server_settings as ss   # (they import this module as they run)
    files = [database, database + "-wal", database + "-shm", key, code, settings_file, os.path.join(data, backup.UNDER_WAY)]
    doc, _ = ss.read_doc()
    for part in ("good", "pending"):   # built-in HTTPS's certificate and key, as the settings file names them
        values = doc.get(part)
        if isinstance(values, dict):
            files += [os.path.join(data, v) for k in ("HTTPS_CERT", "HTTPS_KEY")
                      if isinstance(v := values.get(k), str) and v]
    real = set()
    for p in files:   # one by one: a name that can't be a path is no file
        with contextlib.suppress(OSError, ValueError):
            real.add(_real(p))
    def holding(*named):   # the folder each is named in, and, for a link, the one it points into
        return frozenset(d for p in named if p for d in (_real(os.path.dirname(p) or "."), os.path.dirname(_real(p))))
    whole = {_real(store)} if store else set()
    if keys:   # where a restore stages the receiver's data
        stage = os.path.join(os.path.dirname(keys) or ".", backup.WATCH_STAGE)
        whole |= {_real(stage + suffix) for suffix in ("", ".part", ".old")}
    if watch:   # each profile's daily summary
        whole.add(_real(os.path.join(os.path.dirname(watch) or ".", "profiles")))
    return frozenset(real), holding(key), holding(keys, watch) | {_real(data)}, tuple(whole)


def _installs_own(path, shown=DOC_TYPES, ask=_now):
    """Whether path is the install's own, which is no document: the database with its -wal and -shm (a hard link too), the
    key and the server's own files, what's directly beside the key, what's directly in the data folder or beside the phone
    and watch files unless the type its real name ends in is one of shown (a document's) and no dot begins its name, the
    receiver's folders, what Sanguity writes in the backups folder, and in the data folder the profiles' folders, what
    restores set aside, what's being deleted, updater/, web/ and dot folders. Real paths are compared, letter case aside."""
    from . import backup, server_settings as ss   # (they import this module as they run)
    settings_file = ss.path()
    try:
        st = ask(os.stat, settings_file)
        stat = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
    except OSError:
        stat = None
    files, key_folders, typed_folders, whole = _own_places(
        config.DATA_DIR, config.DB_PATH, config.KEY_FILE, config.SETUP_CODE_FILE, config.BACKUP_DIR, config.WATCH_KEYS,
        config.WATCH_FILE, config.WATCH_STORE, settings_file, stat)
    at, data = _real(path, ask), _real(config.DATA_DIR, ask)
    beside = {os.path.dirname(at), _real(os.path.dirname(path) or ".", ask)}   # where it is, and where it's named
    if at in files or beside & key_folders or any(at == r or at.startswith(r + os.sep) for r in whole):
        return True
    if beside & typed_folders and (os.path.splitext(at)[1][1:] not in shown
                                   or any(os.path.basename(p).startswith(".") for p in (at, path))):
        return True
    backups = _real(config.BACKUP_DIR, ask) + os.sep
    if at.startswith(backups):
        first = at[len(backups):].split(os.sep)[0]
        if (backup.NAME.match(first.removesuffix(".part"))
                or first.startswith((backup.SNAPSHOT, backup.CHECKING, backup.OFFSITE_WORK))):
            return True
    if backup._is_database(path, ask(backup._database_files)):
        return True
    if not at.startswith(data + os.sep):
        return False
    folders = at[len(data) + 1:].split(os.sep)[:-1]
    return bool(folders) and (folders[0] in OWN_FOLDERS or folders[0].startswith(OWN_PREFIXES)
                              or any(x.startswith(".") for x in folders))   # (.deleting-... among them)


def _in_a_place(pid, path, ask=_now):
    """Whether path is where documents are kept: the profile's own folder, and, but for the install's own files
    (_installs_own), the setup build, the record exports or an older install's www/files*/ (resolve_document). A phone
    keeps them in other folders of its data folder too. None for one of the install's own."""
    if _inside(path, profile_dir(pid), ask):
        return True
    if _installs_own(path, ask=ask):
        return None
    roots = [config.BUILD_DIR, config.RECORDS_DIR]
    with contextlib.suppress(OSError):
        roots += [os.path.join(config.LEGACY_WWW, n) for n in ask(os.listdir, config.LEGACY_WWW) if n.startswith("files")]
    if any(_inside(path, r, ask) for r in roots):
        return True
    data, real = ask(os.path.realpath, config.DATA_DIR), ask(os.path.realpath, path)
    return config.PHONE and real.startswith(data + os.sep) and os.sep in real[len(data) + 1:]


def gives_part(page, target):
    """Whether a picture or stylesheet (target) that the HTML record at page links to inside its folder may be given: any,
    for a record in a profile's folder; else not one of the install's own."""
    return _inside(page, os.path.join(config.DATA_DIR, "profiles")) or not _installs_own(target, PART_TYPES)


@functools.lru_cache(maxsize=4)
def _listed(sealed):
    """The (profile, path) pairs of a sealed list, opened once however often they're asked for. Raises what opening and
    reading it raise, which isn't kept."""
    got = json.loads(crypto.dec(sealed))
    return frozenset((x[0], x[1]) for x in got if isinstance(x, list) and len(x) == 2 and isinstance(x[0], int)
                     and isinstance(x[1], str)) if isinstance(got, list) else frozenset()


def _readable(v):
    try:
        _listed(v)
        return True
    except (crypto.KeyError_, ValueError, TypeError, RecursionError):
        return False


def _set_aside(db):
    """The list's values set aside (ASIDE)."""
    v = dbm.meta_get(db, ASIDE)
    try:
        got = json.loads(v) if v else []
    except (ValueError, RecursionError):   # (damaged itself: kept as one more)
        return [v]
    return [str(x) for x in got] if isinstance(got, list) else [v]


def _write_outside(db, pairs):
    """Write the list. One there that can't be read is set aside first, never written over."""
    v = dbm.meta_get(db, OUTSIDE)
    if v is not None and not _readable(v):
        dbm.meta_set(db, ASIDE, json.dumps(_set_aside(db) + [v]))
    dbm.meta_set(db, OUTSIDE, crypto.enc(json.dumps(sorted(map(list, pairs)))))


def outside_documents(db):
    """The (profile, path) pairs listed under OUTSIDE; None where it was never written, none where it can't be read."""
    v = dbm.meta_get(db, OUTSIDE)
    if v is None:
        return None
    try:
        return _listed(v)
    except (crypto.KeyError_, ValueError, TypeError, RecursionError):
        return frozenset()


def _stored_paths(db):
    """(profile, path) of each document row whose path can be opened and is a full one."""
    for r in db.execute("SELECT profile_id, path FROM documents").fetchall():
        with contextlib.suppress(crypto.KeyError_, ValueError, TypeError):
            path = crypto.dec(r[1])
            if isinstance(r[0], int) and isinstance(path, str) and os.path.isabs(path) and "\0" not in path:
                yield r[0], path


def outside_of(db):
    """[[profile, path]] of the files outside those places, and not the install's own, that the database's document rows
    name: what an install from before the list has."""
    return sorted([pid, path] for pid, path in set(_stored_paths(db)) if _in_a_place(pid, path) is False)


def note_outside_documents(db):
    """At start-up: an install from before the list gets it from its own rows, once; and what was set aside that can be
    read by now (its key put back) goes in the list again."""
    with dbm.step(db):
        listed = outside_documents(db)
        if listed is None:
            _write_outside(db, outside_of(db))
            listed = outside_documents(db)
        kept = _set_aside(db)
        back = [v for v in kept if _readable(v)]
        if back:
            _write_outside(db, listed.union(*map(_listed, back)))
            left = [v for v in _set_aside(db) if v not in back]   # (the list that was there may be among them now)
            dbm.meta_set(db, ASIDE, json.dumps(left) if left else None)


def kept_document(db, pid, path, listed=None, ask=_now):
    """path, where a document of profile pid is stored, if it's in a place documents are kept (_in_a_place), or listed
    for that profile under OUTSIDE (or in listed, in its stead) and not the install's own. Else "", which no file is at:
    every reader of documents.path that opens the file asks here first."""
    if not isinstance(path, str) or not os.path.isabs(path) or "\0" in path:
        return ""
    place = _in_a_place(pid, path, ask)
    if place:
        return path
    if place is None:   # the install's own, listed or not
        return ""
    if listed is None:
        listed = ask(outside_documents, db) or ()
    return path if (pid, path) in listed else ""


def unloaded_documents(db, listed):
    """(how many of the database's documents are outside the places documents are kept and not among listed, their folders
    in order)."""
    folders, n = set(), 0
    for pid, path in _stored_paths(db):
        if not kept_document(db, pid, path, listed):
            n, folders = n + 1, folders | {os.path.dirname(path)}
    return n, sorted(folders)


def document_path(db, pid, sealed, ask=_now):
    """kept_document of the path as its row has it, sealed."""
    return kept_document(db, pid, crypto.dec(sealed), ask=ask)


def resolve_document(url, base_dir):
    """The file a document link in data.json points at, or None if it points anywhere it shouldn't.

    build.py writes "records/<export folder>/..." for files inside the record exports; the demo writes paths
    relative to its own output folder. A sources.json "files" prefix (files-.../) used to point into www/, so a
    file not found next to the data is looked for there. Absolute paths, URLs and anything that climbs out with
    .. are refused.
    """
    if not isinstance(url, str) or not url or "://" in url or url.startswith("//") or "\0" in url:
        return None
    rel = url.split("#", 1)[0].split("?", 1)[0].lstrip("/")
    if rel.startswith("records/"):
        root, rel = config.RECORDS_DIR, rel[len("records/"):]
    else:
        root = base_dir
    if not rel or os.path.isabs(rel):
        return None
    path = os.path.join(root, *rel.split("/"))
    if not _inside(path, root):
        return None
    parts = os.path.normpath(rel).replace(os.sep, "/").split("/")
    if root == base_dir and len(parts) > 1 and parts[0].startswith("files") and not os.path.exists(path):
        old = os.path.join(config.LEGACY_WWW, *parts)   # only inside a files*/ folder of the old www/
        if os.path.isfile(old) and _inside(old, os.path.join(config.LEGACY_WWW, parts[0])):
            return os.path.realpath(old)
    return os.path.realpath(path)


def document_url(pid, doc, path, ext):
    """Where the app fetches a document. An HTML record's URL ends in its own file name, so the relative links
    inside it (images, a stylesheet saved beside it) resolve next to it; see main.document_part. ext is the type
    stored for the document, the same one document_part checks."""
    url = f"api/profiles/{pid}/documents/{doc}"
    if ext in HTML_DOCS:
        url += "/" + quote(os.path.basename(path))
    return url


def read_json(path):
    """A JSON file Sanguity wrote (encrypted) or was given (plaintext)."""
    return nesting.loads(crypto.read_file(path), os.path.basename(path))


def _check(data):
    if not isinstance(data, dict) or not isinstance(data.get("events"), list) or not isinstance(data.get("details") or {}, dict) \
            or not isinstance(data.get("labs") or [], list) or not isinstance(data.get("costs") or [], list):
        raise ValueError("it isn't a Sanguity data file (expected an object with an \"events\" list)")


def import_dataset(db, pid, src_dir, version=None, mirror_settings=False, origin="dataset", then=None, unpacked=False,
                   before=None):
    """Load src_dir/data.json (and settings.json, when there is one) into profile pid as one import. It replaces
    the profile's records, or with origin "build" only what the setup build brought before. A settings.json
    replaces the profile's settings (an export loaded back in); with mirror_settings (the setup build) it only
    seeds them the first time, see settings.from_build. then(db, data, folder): more to load from data.json in the
    same transaction (an export's corrections, journal and medication log, export.restore, #589), folder where
    src_dir's files are now. unpacked: src_dir is an export unpacked for this import in imported/ (export.import_archive),
    which becomes the import's own folder, imported/<import id>/ (#945). before(db): what to do first in the same
    transaction (demo mode's reset clears the profile's own, #1176).

    A dataset import replaces every import, so what an earlier one was loaded from in imported/ goes once it's saved
    (left_behind). Document ids stay the same across re-imports for the same file, so links people saved keep
    working (an export loaded again: by the file's place in it). Returns the number of documents indexed.
    """
    data = read_json(os.path.join(src_dir, "data.json"))
    _check(data)
    shown = {str(e.get("id")) for e in data["events"] if isinstance(e, dict)}
    data["details"] = {k: v for k, v in (data.get("details") or {}).items() if str(k) in shown}   # what the page can open
    from . import one_import
    one_import.join(data)   # (#2041) an export's lab days of one date, from several imports: one, as an upload has it
    os.makedirs(profile_dir(pid), exist_ok=True)
    folder, gone = src_dir, []
    try:
        with dbm.transaction(db):
            if before:
                before(db)
            old = records.imports(db, pid, "build" if origin == "build" else None)
            old_events = [records._dec(r["body"]) for r in db.execute(
                "SELECT body FROM events WHERE profile_id=? AND import_id IN (SELECT value FROM json_each(?))",
                (pid, json.dumps(old)))] if origin == "build" else []
            q = """SELECT id, path, ext FROM documents
                   WHERE profile_id=? AND (import_id IS NULL OR import_id IN (SELECT value FROM json_each(?)))"""
            known = {crypto.dec(r["path"]): (r["id"], r["ext"]) for r in db.execute(q, (pid, json.dumps(old)))}
            if unpacked:   # the same file of an export loaded before, at the same place in it: the same document
                known.update({os.path.realpath(os.path.join(src_dir, rel)): v for p, v in list(known.items()) if (rel := _in_imported(pid, p))})
            keep, n = index_documents(db, pid, data.get("details") or {}, lambda url: resolve_document(url, src_dir), known)
            iid = records.store(db, pid, data, origin)
            link_documents(db, iid, keep)
            if origin == "dataset" and not unpacked and not config.PHONE:   # loaded from the folder given: they stay there
                places = {p: _in_a_place(pid, p) for p, v in known.items() if v[0] in keep}
                if any(place is None and os.path.isfile(p) for p, place in places.items()):
                    raise ValueError(OWN_PLACE)   # (nothing of the transaction is saved)
                listed = outside_documents(db)
                new = {(pid, p) for p, place in places.items() if place is False}
                if listed is None:   # none yet: what the records here name already, and these
                    listed = frozenset(map(tuple, outside_of(db)))
                    new, write = new | listed, True
                else:
                    write = not new <= listed
                if write:
                    _write_outside(db, new | listed)
            if unpacked:
                folder = _own_folder(db, pid, iid, src_dir)
            if origin == "build":   # (#1190) a lab re-filed under another test stays there after a rebuild
                from . import labmap
                labmap.follow_rebuild(db, pid, old, iid)
                if old:   # (#1544) the name given to the build's import, and a records request's link to it, follow it
                    db.execute("UPDATE imports SET name=(SELECT name FROM imports WHERE id=?) WHERE id=?", (old[-1], iid))
                    db.execute("""UPDATE records_requests SET import_id=? WHERE profile_id=?
                                  AND import_id IN (SELECT value FROM json_each(?))""", (iid, pid, json.dumps(old)))
            records.drop(db, pid, old)   # and, by cascade, the documents the new import no longer links to
            if old_events:   # a rebuild: edits on build events whose title changed follow them
                edits.follow_rebuild(db, pid, old_events, data["events"])
            db.execute("DELETE FROM documents WHERE profile_id=? AND import_id IS NULL", (pid,))
            src_settings = os.path.join(folder, "settings.json")
            if mirror_settings:
                settings.from_build(db, pid, src_settings)
            elif os.path.isfile(src_settings):
                values = settings.from_file(settings.read_file(src_settings), where=src_settings)
                if "milestones" not in values and milestones.old(data):   # an export from before #39 kept them in data.json
                    values["milestones"] = milestones.clean(milestones.old(data), src_settings)
                settings.replace_profile(db, pid, values)
                db.execute("UPDATE profiles SET settings_seeded=1 WHERE id=?", (pid,))
            db.execute("UPDATE profiles SET build_mtime=? WHERE id=?", (version, pid))
            if then:
                then(db, data, folder)
            if origin == "dataset":
                gone = left_behind(db, pid, keep=[folder])
                # (#1729) the uploads an earlier export put back are no longer its load's: undoing this one keeps them
                from . import uploads
                db.execute("UPDATE uploads SET put_back=1 WHERE profile_id=? AND put_back=?", (pid, uploads.LOADED))
    except BaseException:
        if folder != src_dir:   # moved into its import's folder, which wasn't saved: back where it was unpacked
            os.replace(folder, src_dir)
        raise
    remove(gone)
    return n


def imported_dir(pid, iid=None):
    """Where server.manage import unpacks an export (export.import_archive): imported/, and in it each import's own
    folder, imported/<import id>/ (#945). An older version unpacked it into imported/ itself."""
    base = os.path.join(profile_dir(pid), IMPORTED)
    return base if iid is None else os.path.join(base, str(int(iid)))


def _in_imported(pid, path):
    """Where path is in the export it was unpacked from, if it's in imported/: its path in imported/<id>/ (or in the
    folder unpacked for an import being saved, .new-…), or in imported/ itself, an older version's. Else None."""
    base = os.path.realpath(imported_dir(pid))
    if not _inside(path, base) or os.path.realpath(path) == base:
        return None
    parts = os.path.relpath(os.path.realpath(path), base).split(os.sep)
    if parts[0].isdigit() or parts[0].startswith(UNPACKING):
        parts = parts[1:]
    return os.path.join(*parts) if parts else None


def _own_folder(db, pid, iid, src):
    """(#945) Inside import iid's transaction: the export unpacked for it (src, in imported/) becomes its own folder,
    imported/<iid>/, and its documents' paths go with it (one kept from the export loaded before, by the file's place
    in it, too). Returns the folder."""
    dest = imported_dir(pid, iid)
    if os.path.lexists(dest):   # (an id is never given again, #512: nothing of another import's)
        remove([dest])
    os.replace(src, dest)
    for r in db.execute("SELECT id, path FROM documents WHERE import_id=?", (iid,)).fetchall():
        rel = _in_imported(pid, crypto.dec(r["path"]))
        if rel:
            db.execute("UPDATE documents SET path=? WHERE id=?", (crypto.enc(os.path.realpath(os.path.join(dest, rel))), r["id"]))
    return dest


def left_behind(db, pid, keep=(), older=True):
    """(#945) What's in imported/ that no import is loaded from, inside a transaction: every import's folder but those
    in keep (a dataset import being saved replaces every import: its own, or the folder it's loaded from), what an
    import being saved left half unpacked, and (older) what an older version unpacked into imported/ itself; never one
    a document of the profile is stored in. None while the imports' or documents' table isn't sound (tables_sound).
    imported/ itself where all of it goes. A watch file the profile reads among
    them is let go, and the imports' own watch data merged again without it. Returns the paths to remove once it's
    committed (remove): none on a phone whose database may lack an import (phone.may_clear)."""
    from . import phone, watch_store
    base = imported_dir(pid)
    if not os.path.isdir(base) or os.path.islink(base) or not phone.may_clear():
        return []
    try:
        held = [crypto.dec(r["path"]) for r in db.execute("SELECT path FROM documents WHERE profile_id=?", (pid,))]
    except (crypto.KeyError_, ValueError) as e:   # it may be stored in any of them: all stay, for a later start
        phone.passed_over(type(e).__name__)
        return []
    names = os.listdir(base)
    out = [p for n in names for p in [os.path.join(base, n)]
           if (older or n.isdigit() or n.startswith(UNPACKING)) and not any(_inside(k, p) for k in keep) and not any(_inside(h, p) for h in held)]
    if out and not tables_sound(db, "imports", "documents"):
        return []
    if len(out) == len(names) and not any(_inside(k, base) for k in keep):
        out = [base]
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    if r and r["watch_file"] and any(_inside(r["watch_file"], p) for p in out):
        db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (pid,))
        side = watch_store.side_path(pid)   # the imports' merged beside it: merged again into the profile's own file
        watch_store.rebuild(db, pid, prune=False)
        out += [side] if os.path.isfile(side) else []
    return out


def sweep_imported(db):
    """At start-up (#945): what a stop left in each profile's imported/ that no import is loaded from (left_behind): the
    folder of an import replaced or undone, and one half unpacked. What an older version unpacked into imported/ itself
    goes where an import's own folder is there (it replaced that one), or no command-line import is left; else it may be
    the one that's left's, and stays until that one is replaced or undone. And in what's kept, what an export loaded
    before #918 kept that's never kept now (#948, export.LEFT_OUT: its activity log, its cycle records). Returns how
    many folders and files were removed."""
    from . import export
    n = 0
    for (pid,) in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        if not os.path.isdir(imported_dir(pid)):
            continue
        live = [r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND origin='dataset'", (pid,))]
        own = [imported_dir(pid, i) for i in live if os.path.isdir(imported_dir(pid, i))]
        with dbm.transaction(db):
            gone = left_behind(db, pid, keep=own, older=bool(own) or not live)
        remove(gone)
        n += len(gone)
        for d in own + ([imported_dir(pid)] if live and not own else []):
            for name in sorted(export.LEFT_OUT):
                p = os.path.join(d, *name.split("/"))
                if os.path.isfile(p) and not os.path.islink(p):
                    os.remove(p)
                    n += 1
                    with contextlib.suppress(OSError):   # its folder too, cycle/, left empty
                        if os.path.dirname(p) != d:
                            os.rmdir(os.path.dirname(p))
    return n


def index_documents(db, pid, details, locate, known=None):
    """Give each document link in details ({"type": "file", "url": ...}) a document id, and point its url at the
    app's route for it (keeping any #fragment). locate(url) is the file the link names, or None, which drops the
    link. A file already in known ({path: (document id, ext)}) keeps its id. Call inside the import's transaction,
    then link_documents once the import exists. Returns (the document ids used, the number of links indexed)."""
    known = {} if known is None else known
    keep, n = set(), 0
    for d in details.values():
        if not isinstance(d, dict) or d.get("type") != "file":
            continue
        path = locate(d.get("url"))
        if not path:
            d["url"] = None
            continue
        ext = (d.get("ext") or os.path.splitext(path)[1].lstrip(".")).lower()[:10]
        doc, had = known.get(path, (None, None))
        if not doc:
            doc = secrets.token_urlsafe(16)
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, ?)", (doc, pid, crypto.enc(path), ext))
        elif had != ext:   # same file, newly described as another type
            db.execute("UPDATE documents SET ext=? WHERE id=?", (ext, doc))
        known[path] = (doc, ext)
        keep.add(doc)
        frag = d["url"].split("#", 1)[1] if "#" in d["url"] else ""
        d["url"] = document_url(pid, doc, path, ext) + ("#" + frag if frag else "")
        n += 1
    if n:   # (#1129) its text read once the import is saved (else at the thread's next look, ocr.TICK)
        from . import ocr
        dbm.after_commit(db, ocr.wake)
    return keep, n


def link_documents(db, import_id, doc_ids):
    """Make the documents index_documents gave out belong to the import, so they go when it does."""
    db.executemany("UPDATE documents SET import_id=? WHERE id=?", [(import_id, d) for d in doc_ids])


def build_version():
    """Which setup build is there: the modification time and size of its data.json and of its settings.json, so
    adding, editing, replacing (even with an older file) or removing either changes it (a changed settings.json is
    then reported, see settings.from_build). None when there is no build. Stored in profiles.build_mtime."""
    def sig(name):
        try:
            st = os.stat(os.path.join(config.BUILD_DIR, name))
        except OSError:
            return None
        return f"{st.st_mtime_ns}:{st.st_size}"
    data = sig("data.json")
    return None if data is None else f"{data}|{sig('settings.json') or '-'}"


def sync_build(db, pid=None):
    """Re-import the setup build into linked profiles whose copy is older than it (after `setup rebuild`).
    Returns {profile id: why} for those the current build couldn't be loaded into (empty when all is well)."""
    m = build_version()
    if m is None:
        return {}
    q = "SELECT id, build_mtime FROM profiles WHERE linked_build=1" + (" AND id=?" if pid is not None else "")
    rows = db.execute(q, (pid,) if pid is not None else ()).fetchall()
    stale = [r["id"] for r in rows if r["build_mtime"] != m or not records.imports(db, r["id"], "build")]
    with _lock if stale else contextlib.nullcontext():   # don't queue behind another profile's import for nothing
        for p in stale:
            cur = db.execute("SELECT build_mtime FROM profiles WHERE id=?", (p,)).fetchone()
            if not cur or (cur["build_mtime"] == m and records.imports(db, p, "build")) or _failed.get(p, (None,))[0] == m:
                continue
            # a bad build must not take the app down: the profile keeps its last good copy (if any) and the
            # problem goes to the log; the next rebuild is tried afresh
            try:
                import_dataset(db, p, config.BUILD_DIR, m, mirror_settings=True, origin="build", then=_demo_own(p))
                _failed.pop(p, None)
                activity.log(db, "reload", profile_id=p, actor=activity.SETUP_BUILD)
            except Exception as e:
                _failed[p] = (m, f"{type(e).__name__}: {e}")   # (shown to its admins: build_error)
                log.exception("couldn't load the built records into profile %s", p)
    return {r["id"]: _failed[r["id"]][1] for r in rows if _failed.get(r["id"], (None,))[0] == m}


def _demo_own(pid):
    """then() for the setup build: when it's the demo (docker/setup.py keeps it for an install that started with it), its
    schedule and logged doses, as the profile's own, those of the build before replaced (demo.own_parts, #1286)."""
    def then(db, data, folder):
        if str(data.get("source") or "").startswith("Sanguity demo"):
            from . import demo
            demo.own_parts(db, pid, data, renew=True)
    return then


def build_error(pid):
    """Why the latest setup build couldn't be loaded into this profile, or None."""
    f = _failed.get(pid)
    return f[1] if f and f[0] == build_version() else None


DELETING = ".deleting-"   # profiles/.deleting-<id>/: a profile's folder while its deletion is saved


def _deleting_dir(pid):
    return os.path.join(config.DATA_DIR, "profiles", f"{DELETING}{int(pid)}")


def _put_back(aside, folder):
    """A folder moved aside put back where it was (#932): renamed back if nothing is there, else moved in beside
    what was written there meanwhile, entry by entry, never onto it (a file written since is the newer one)."""
    if not os.path.lexists(folder):
        os.replace(aside, folder)
        return
    for n in os.listdir(aside):
        src, dst = os.path.join(aside, n), os.path.join(folder, n)
        if not os.path.lexists(dst):
            os.replace(src, dst)
        elif os.path.isdir(src) and not os.path.islink(src) and os.path.isdir(dst) and not os.path.islink(dst):
            _put_back(src, dst)
    shutil.rmtree(aside, ignore_errors=True)


def delete_profile(db, pid, noted=None):
    """Remove a profile: its records, settings, its folder (anything imported), document index, memberships and
    activity, and the watch receiver is asked to delete what it keeps for it (watch_keys.forget, #588; the caller
    publishes the secrets file after). Original exports are never touched.
    The lab-name matches its own reviews made go with it (labmap.forget_profile, #591).
    The folder is moved aside only once the write lock is held (#932), so a save that holds it (a pull keeping what its
    source sent, an import's watch data) has written its files first and they go too; and it's removed once the database
    change is committed, with anything written to the profile's folder meanwhile by what doesn't take the lock (a file
    being uploaded). A failure puts it back, beside anything written meanwhile, never onto it; what a stop part-way
    leaves is put back or removed at the next start (sweep). noted: called with db in the deletion's own transaction.
    Returns what was deleted: {"name", "members", "linked_build" (it had the setup build's records), "lab_matches"}.
    Its tables are profile_tables(): clear_profile empties the same ones and keeps the profile (demo mode's reset, #1176)."""
    from . import watch_keys
    folder, aside, moved = profile_dir(pid), _deleting_dir(pid), False
    try:
        with dbm.transaction(db):
            p = db.execute("SELECT name, linked_build, uid FROM profiles WHERE id=?", (pid,)).fetchone()
            built = bool(p["linked_build"] and records.imports(db, pid, "build"))   # (#1101: linked, but it may have none)
            members = db.execute("SELECT COUNT(*) FROM memberships WHERE profile_id=?", (pid,)).fetchone()[0]
            shutil.rmtree(aside, ignore_errors=True)   # what an earlier deletion of it left: it all goes now
            if os.path.isdir(folder):
                os.replace(folder, aside)
                moved = True
            watch_keys.forget(db, pid)
            from . import labmap   # the lab-name matches its reviews made (#591), while its imports are there
            matches = labmap.forget_profile(db, pid)
            for t in profile_tables(db) if config.PHONE else ():   # (the cascade goes by indexes, and a phone's may lack a row)
                db.execute(f'DELETE FROM "{t}" NOT INDEXED WHERE profile_id=?', (pid,))
            db.execute("DELETE FROM profiles WHERE id=?", (pid,))   # cascades: records, memberships, documents, activity
            from . import docviews   # the members' saved Documents views of it
            docviews.drop_without_access(db, p["uid"])
            if p["linked_build"]:   # don't bring it back from the build on the next start
                dbm.meta_set(db, "build_unlinked", "1")
            if noted:
                noted(db)
    except BaseException:
        if moved and os.path.isdir(aside):
            _put_back(aside, folder)
        raise
    for d in (aside, folder):
        shutil.rmtree(d, ignore_errors=True)
    _failed.pop(pid, None)
    records.forget(pid)
    return {"name": p["name"], "members": members, "linked_build": built, "lab_matches": matches}


def profile_tables(db):
    """(#1176) The tables a profile's deletion empties: each with a foreign key profile_id → profiles (ON DELETE
    CASCADE), read from the schema, so a table added later is among them. Sorted names."""
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    return sorted(t for t in names if any(f["table"] == "profiles" and f["from"] == "profile_id"
                                          for f in db.execute(f'PRAGMA foreign_key_list("{t}")')))


def import_tables(db):
    """(#1176) Those of profile_tables whose rows an import owns: a foreign key import_id → imports, ON DELETE CASCADE."""
    return {t for t in profile_tables(db)
            if any(f["table"] == "imports" and f["from"] == "import_id" and f["on_delete"] == "CASCADE"
                   for f in db.execute(f'PRAGMA foreign_key_list("{t}")'))}


def clear_profile(db, pid, keep=("memberships",)):
    """(#1176, demo mode's reset) Empty profile pid of what its deletion takes (profile_tables) but the tables in keep,
    keeping the profile's row; inside a transaction() only. The photo files of the journal photos and insurance plans
    it deletes go once that commits (dbm.after_commit), never if it rolls back. The lab-name matches its reviews made
    go as in delete_profile (labmap.forget_profile); the watch receiver's slot stays (never watch_keys.forget: the
    profile isn't gone). Returns {table: rows deleted}."""
    if dbm._after.get(id(db)) is None:
        raise RuntimeError("clear_profile runs inside a transaction")
    from . import insurance, journal_photos, labmap
    tables = [t for t in profile_tables(db) if t not in keep]
    files = []
    if "journal_photos" in tables:
        files += [(journal_photos._unlink, r[0]) for r in
                  db.execute("SELECT file FROM journal_photos WHERE profile_id=?", (pid,)) if r[0]]
    if "insurance_plans" in tables:
        files += [(insurance._unlink, f) for r in
                  db.execute("SELECT front, back FROM insurance_plans WHERE profile_id=?", (pid,)) for f in r if f]
    if files:
        dbm.after_commit(db, lambda: [unlink(pid, f) for unlink, f in files])
    labmap.forget_profile(db, pid)
    gone = {t: db.execute(f'DELETE FROM "{t}" WHERE profile_id=?', (pid,)).rowcount for t in tables}
    records._bump(db, pid)
    return gone


def tables_sound(db, *tables):
    """Whether SQLite finds each of these tables and its indexes sound. Asked before files are removed because a table
    doesn't name them: a damaged table can give fewer rows without an error, as can an index that lacks one. Where one
    isn't sound, or can't be checked, a log line says so, once a table until the next start."""
    for t in tables:
        try:
            if [r[0] for r in db.execute(f"PRAGMA integrity_check({t})")] == ["ok"]:
                continue
            why = "isn't sound"
        except sqlite3.Error as e:   # (busy or unreadable just now is no finding of damage)
            why = f"couldn't be checked ({type(e).__name__})"
        if t not in _said:
            _said.add(t)
            log.error("the database's %s table %s, so no files are removed by what it says. Run Check a backup and restore "
                      "a backup that checks out (the README's Backup and restore).", t, why)
        return False
    return True


def _numbered(data=None):
    """profiles/' folders (the data folder's, or data's) named by a profile id, a <id>/ or a .deleting-<id>/ (never a link,
    nor anything else there): [(id, name, path)]."""
    base = os.path.join(data or config.DATA_DIR, "profiles")
    try:
        names = os.listdir(base)
    except OSError:
        return []
    out = []
    for n in names:
        path = os.path.join(base, n)
        if os.path.islink(path) or not os.path.isdir(path):
            continue
        pid = n[len(DELETING):] if n.startswith(DELETING) else n
        if pid.isdigit() and pid.isascii():
            out.append((int(pid), n, path))
    return out


def _count_past(db, top):
    """The profiles' id count moved past top, so no new profile is given an id up to it (#588)."""
    if not db.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name='profiles'", (top,)).rowcount:
        db.execute("INSERT INTO sqlite_sequence(name, seq) VALUES('profiles', ?)", (top,))


def _given(db):
    """The highest profile id this database has given out: its count (AUTOINCREMENT since schema version 39), never
    below a profile it has."""
    return db.execute("""SELECT MAX(IFNULL((SELECT seq FROM sqlite_sequence WHERE name='profiles'), 0),
                                    IFNULL((SELECT MAX(id) FROM profiles), 0))""").fetchone()[0]


UNCOUNTED = "profiles.uncounted"   # meta: set by schema version 39 on a database in use before it (#1215)


def _holds_a_file(path):
    """Whether a folder has a file anywhere in it (one it can't read all of is taken as having one)."""
    failed = []
    for _, _, files in os.walk(path, onerror=failed.append):
        if files or failed:
            return True
    return bool(failed)


def check_folders(db, data=None):
    """(#1215) First at start-up, and before any server.manage command on the database: raises SystemExit, saying what
    to do, when profiles/ holds numbered folders (a <id>/ or .deleting-<id>/) above the ids this database has given out.
    They aren't a deleted profile's of its own (sweep removes those): it's a new database, or not theirs, and going on
    would delete them, uploads, documents and photos, as a deleted profile's (sweep), or move the count past them, so
    the next start would (create_profile, #588). Nothing is changed before it stops. A database from before schema
    version 39 gave its ids out uncounted (UNCOUNTED): it takes the folders it finds as its own, once, the count moved
    past them, as they were before. A folder with no file in it (create_profile's, its transaction rolled back: first-run
    setup's) holds nothing to lose: it's left to sweep, as before. With data, a folder the database isn't in place in yet
    (phone_backup's restore), its profiles/ is the one looked at."""
    _said.clear()   # (a start: tables_sound says what it finds again)
    if dbm.meta_get(db, UNCOUNTED):
        with dbm.transaction(db):
            if (top := max((pid for pid, _, _ in _numbered(data)), default=0)):
                _count_past(db, top)
            dbm.meta_set(db, UNCOUNTED, None)
    top = _given(db)
    found = sorted((pid, n) for pid, n, path in _numbered(data) if pid > top and _holds_a_file(path))
    if not found:
        return
    base = os.path.join(data or config.DATA_DIR, "profiles")
    names = ", ".join(f"{n}/" for _, n in found)
    raise SystemExit(
        f"{base} holds {len(found)} profile folder{'s' if len(found) > 1 else ''} this database never made ({names}): "
        "the database is new, or not theirs (sanguity.db deleted, or removed when it was damaged, or another one put "
        "in its place). The app doesn't start on it, so none of them is deleted as a deleted profile's, and nothing in "
        "them was changed. With the app stopped, put back the very sanguity.db they were made with, if you have it "
        "(not an older copy: its start removes the uploads and photos it doesn't know), or restore the backup they "
        "belong with (docker compose stop app web receiver, then docker compose run --rm --no-deps app python -m "
        "server.manage restore /backups/sanguity-backup-YYYYMMDD-HHMMSS.tar.gz; the all-in-one container (Unraid): "
        "stop it and run the restore with the same folders; the README's Backup and restore). To start afresh without "
        f"them, on purpose, move {base} out of the data folder (on the host: profiles/ in the app's data folder, ./data "
        "beside compose.yaml unless .env's DATA_DIR says otherwise) and start the app again.")


def sweep(db):
    """At start-up (#932): what a profile's deletion stopped part-way left in profiles/. A .deleting-<id>/ goes, or is
    put back if its profile is still there (the app stopped before the deletion was saved); a <id>/ that no profile
    owns goes (written after its profile was deleted, by something that doesn't hold the write lock). The profiles' id
    count is moved past them first, so no new profile is given one of their ids (#588). Nothing else there is touched.
    The start has stopped already if any is above the ids this database gave out (check_folders, #1215).
    Who owns one is read from the profiles' table itself, never from an index of it; while that table isn't sound
    (tables_sound) folders are only put back, none removed.
    On a phone whose database may lack a profile (phone.may_clear) one is only put back. Returns how many folders were removed."""
    from . import phone
    may = phone.may_clear()
    live = {r[0] for r in db.execute("SELECT id FROM profiles NOT INDEXED")}
    gone = []
    for pid, n, path in _numbered():
        if pid in live:
            if n.startswith(DELETING):
                _put_back(path, profile_dir(pid))
            continue
        if may:
            gone.append((pid, path))
    if gone and not tables_sound(db, "profiles"):
        gone = []
    if gone:
        _count_past(db, max(p for p, _ in gone))
    for _, path in gone:
        shutil.rmtree(path, ignore_errors=True)
    return len(gone)


def link_build(db, pid):
    """Load the setup build into a profile and keep it in step with rebuilds (undoes the unlinking above)."""
    db.execute("UPDATE profiles SET linked_build=1, build_mtime=NULL, watch_file=IFNULL(watch_file, ?) WHERE id=?",
               (config.WATCH_FILE, pid))
    dbm.meta_set(db, "build_unlinked", None)
    _failed.pop(pid, None)
    return sync_build(db, pid)


def create_profile(db, name, owner_id=None, linked_build=False, watch_file=None):
    """A new profile, its id never one a profile had (AUTOINCREMENT, schema version 39) nor one a folder or receiver
    slot left on disk is named by (#588): that profile's phone data would be the new one's. Saved whole, with its owner,
    or not at all: one cut off between the two would be nobody's, seen and deleted by no one in the app."""
    from . import watch_keys, whats_new
    with contextlib.nullcontext() if db.in_transaction else dbm.transaction(db):
        if (top := watch_keys.leftover_ids(db)):
            _count_past(db, top)
        cur = db.execute("INSERT INTO profiles(name, created, linked_build, watch_file) VALUES(?, ?, ?, ?)",
                         (bidi.strip(name), dbm.now(), int(linked_build), watch_file))   # (#1818) shown as typed
        pid = cur.lastrowid
        if owner_id is not None:
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (owner_id, pid))
            whats_new.start(db, owner_id, pid)   # (#1670) its marker, at 0: what's imported into it after is news to them
        os.makedirs(profile_dir(pid), exist_ok=True)
    return pid


DEFAULT_NAME = "My records"   # the setup build's profile, until first-run setup names it (main.setup, #492)


def bootstrap(db):
    """First start: the existing single-person data (the setup build) becomes the first profile. Not again after
    its profile was deleted (server.manage link-build loads it into a profile on purpose)."""
    if db.execute("SELECT 1 FROM profiles LIMIT 1").fetchone() or build_version() is None or dbm.meta_get(db, "build_unlinked"):
        return None
    pid = create_profile(db, DEFAULT_NAME, linked_build=True, watch_file=config.WATCH_FILE)
    sync_build(db, pid)
    return pid


MIGRATED = "data-before-v10.json"   # the records file as versions before #934 kept it once it was loaded
IMPORTED = "imported"   # exports server.manage import unpacked into the profile's folder (export.import_archive, #945)
UNPACKING = ".new-"     # in imported/: an export being unpacked for an import not saved yet


def forget_dataset(db, pid, iid):
    """A dataset import (server.manage import) being undone, inside its transaction, after its records and documents
    are dropped (#934): what it was loaded from, kept in the profile's folder, goes with it. That's the export
    export.import_archive unpacked into its own folder in imported/ (its data.json holds every record, beside its
    documents, settings and watch data; #945), and whatever else is there, as no other import is loaded from it (a
    dataset import replaces every import: left_behind, which leaves a folder a document of another import is stored
    in and lets go of a watch file in it); and a records file from before schema version 10 an older version kept.
    Returns the paths to remove once the undo has committed."""
    out = [p for p in (os.path.join(profile_dir(pid), MIGRATED),) if os.path.isfile(p)]
    return out + left_behind(db, pid)


def remove(paths):
    """Remove files and folders (forget_dataset's, once the undo has committed)."""
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            with contextlib.suppress(FileNotFoundError):
                os.remove(p)


def migrate_files(db):
    """Load each profile's data.json, where its records were kept before schema version 10, into the tables as one
    import (the setup build's, for a linked profile, so the next rebuild replaces it), then delete the file: every
    record is in the tables, and undone they'd stay in it (#934; versions before kept it as data-before-v10.json,
    deleted here too). Its document links already point at the profile's documents, which become the import's.
    One that can't be read was never loaded: it stays, whatever was imported since. Returns the number of profiles
    loaded."""
    from . import repairs
    n, left = 0, []
    for r in db.execute("SELECT id, linked_build FROM profiles ORDER BY id").fetchall():
        pid, path = r["id"], data_path(r["id"])
        with contextlib.suppress(FileNotFoundError):   # loaded by an older version, which kept it (#934)
            os.remove(os.path.join(profile_dir(pid), MIGRATED))
        if not os.path.isfile(path):
            continue
        try:
            data = read_json(path)
            _check(data)
        except Exception as e:   # weakened: not new; left where it is, counted, for someone to look at; the app still starts
            print(f"Couldn't move profile {pid}'s records into the database ({type(e).__name__}); "
                  f"{path} is left as it was.", flush=True)
            left.append(f"profile {pid}")
            continue
        if not records.imports(db, pid):   # else loaded already, by a start that stopped before moving the file
            with dbm.transaction(db):
                iid = records.store(db, pid, data, "build" if r["linked_build"] else "dataset")
                db.execute("UPDATE documents SET import_id=? WHERE profile_id=? AND import_id IS NULL", (iid, pid))
            n += 1
        os.remove(path)
    repairs.tried(db, "profiles.files", left)
    return n


def repair_state(db):
    """migrate_files' (repairs.py)."""
    from . import repairs
    return repairs.state(db, {"profiles.files": lambda: any(
        os.path.isfile(data_path(r[0])) for r in db.execute("SELECT id FROM profiles"))})
