"""The phone app's Add: files it picked, or was sent by another app, become an import (routes_phone_add.py).

The app leaves plain copies in its temporary folder, as adding/0, adding/1, …, and sends their names in that order. add()
seals each as a file of a new upload (uploads.py), finishes that and queues its import (jobs.py), as the web page's
three requests do. Of the disk it takes those numbered files alone, as many as were named: no path is ever in a request,
and a link, a folder or anything else that isn't a plain file is refused. A name is another app's word: it's only shown,
and gives the ending the importers go by (clean).

A plain copy is gone at every end: each as soon as it's sealed, the folder once the request ends, whatever came of it,
and what a stop leaves at the next start (clear, before anything else there). A refusal leaves no upload either; what a
stop leaves of one, sealed, is cleared at the next start too (sweep): nobody could go on with it.

scan() makes one document of pages the app scanned, left as scan/0, scan/1, … in the same way: an import of its own, with its
Undo. Those stay when it fails, as the paper may be out of reach by then, until it's saved, the person gives them up
(scan_done) or the next start.
"""
import contextlib, datetime, logging, os, re, secrets, shutil, sqlite3, stat, tempfile, threading, unicodedata

from . import activity, bidi, clock, config, crypto, cycle_tracking, db as dbm, doc_add, export, jobs, phone_backup, sandbox, uploads

FOLDER = "adding"             # what the app fills, in the temporary folder
SCAN = "scan"                 # ... and where it leaves scanned pages
TAKEN = "sanguity-adding-"    # ... and what it's renamed to once a request has it, so the app can fill the next
NONE_SAID = "Nothing was picked, so nothing was added."
UNREAD_SAID = "What you picked couldn't be read, so nothing was added. Pick it again."
FULL_SAID = "There isn't enough space on this phone to add this. Nothing was saved. Free some space, then add it again."
NO_PAGES_SAID = "There are no scanned pages to save."
PAGES_SAID = "The scanned pages couldn't be read, so nothing was saved. Try again, or scan them again."
SCAN_FULL_SAID = "There isn't enough space on this phone to save this scan. Your pages are here only until Sanguity closes. Leave it open, free some space, then save again."
COUNT_SAID = "Say how many pages were scanned."
OTHER_PAGES_SAID = "The pages here aren't all of this scan, or not only this scan's, so nothing was saved. Scan them again."
AHEAD_SAID = "That day is still to come. Give the date on the paper."
BACKUP_SAID = "This is a Sanguity backup. Bringing it back replaces everything on this phone."
TITLE_SAID = f"A title is at most {doc_add.TITLE_MAX} characters."
DAY_SAID = "Give the date on the paper as a day of the calendar."
ADDING = "phone_adding:"      # the meta row there is for an upload, by its id, from its first moment until its import is queued
NAME_BYTES, ENDING_BYTES = 200, 20   # the longest a name is kept, and its ending
log = logging.getLogger("sanguity")


class Refused(Exception):
    """Why nothing was added, for the person, with an HTTP status."""
    def __init__(self, said, status=400):
        super().__init__(said)
        self.status = status


class Backup(Refused):
    """One of the files is a backup made on a phone: it's brought back, not added."""
    def __init__(self):
        super().__init__(BACKUP_SAID, 409)


# ---------------------------------------------------------------- the plain copies

def _temporary():
    """The temporary folder; by TMPDIR where Python finds none it can use, as on a full phone. None with neither."""
    try:
        return tempfile.gettempdir()
    except FileNotFoundError:
        return os.environ.get("TMPDIR")


def _remove(path):
    """path, whatever it is, never followed if it's a link."""
    with contextlib.suppress(OSError):
        if stat.S_ISDIR(os.lstat(path).st_mode):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.remove(path)


def clear():
    """At a start: the plain copies a stop left, and the empty files of one that was about to be read (sandbox.nameless)."""
    folder = _temporary()
    with contextlib.suppress(OSError):
        for name in os.listdir(folder) if folder else ():
            if name in (FOLDER, SCAN) or name.startswith((TAKEN, sandbox.NAMELESS)):
                _remove(os.path.join(folder, name))


@contextlib.contextmanager
def taken():
    """The folder the app filled, out of its way under another name and removed when the block ends, however it does; None
    with none there. A phone found full in the block, by the database too, is Refused in words."""
    folder = _temporary() or ""
    path = os.path.join(folder, TAKEN + secrets.token_hex(8))
    try:
        os.rename(os.path.join(folder, FOLDER), path)
    except FileNotFoundError:
        path = None
    except OSError:   # there, and it won't move: as on a full phone, and nothing plain is left all the same
        _remove(os.path.join(folder, FOLDER))
        raise Refused(FULL_SAID, 507) from None
    try:
        yield path
    except (OSError, sqlite3.Error) as e:
        if phone_backup._is_full(e):
            raise Refused(FULL_SAID, 507) from None
        raise
    finally:
        if path is not None:
            _remove(path)


@contextlib.contextmanager
def _folder(path):
    at = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        yield at
    finally:
        os.close(at)


def _size(at, n):
    """The size of plain copy n in the open folder at; OSError if it isn't a plain file."""
    st = os.stat(str(n), dir_fd=at, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode):
        raise OSError("not a plain file")
    return st.st_size


def _open(at, n):
    fd = os.open(str(n), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=at)
    f = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        f.close()
        raise OSError("not a plain file")
    return f


# ---------------------------------------------------------------- their names

_CONTROLS = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _cut(text, most):
    return text.encode("utf-8")[:most].decode("utf-8", "ignore")


def clean(name):
    """A name as it's kept: one part of a path, without control characters or direction controls, NAME_BYTES long at
    most with its ending as it was; "File" where nothing is left of it."""
    name = _CONTROLS.sub(" ", bidi.strip(crypto.mended(name))).replace("/", "_").replace("\\", "_")
    name = " ".join(unicodedata.normalize("NFC", name).split())
    if name.startswith("."):   # ".zip" keeps its ending, and no name is ".."
        rest = name.lstrip(". ")
        name = rest if os.path.splitext(rest)[1] else f"File.{rest}" if rest else "File"
    name = re.sub(r"^([A-Za-z]):", r"\1_", name)   # a drive's letter, to uploads.clean_path
    stem, ending = os.path.splitext(name)
    if len(ending.encode("utf-8")) > ENDING_BYTES:
        stem, ending = name, ""
    return (_cut(stem, NAME_BYTES - len(ending.encode("utf-8"))).rstrip() + ending) or "File"


def _places(name):
    """What a file of this name takes up in an upload: its name, and a zip the folder it's unpacked into."""
    name = name.casefold()
    return {name, name[:-4]} if name.endswith(".zip") else {name}


def apart(names):
    """names, each clean and no two alike: files of one name, from two folders, are "a.pdf" and "a (2).pdf"."""
    out, held, last = [], set(), {}
    for name in map(clean, names):
        stem, ending = os.path.splitext(name)
        n, one = last.get(name.casefold(), 1), name
        while _places(one) & held:
            n += 1
            one = f"{stem} ({n}){ending}"
        last[name.casefold()] = n
        held |= _places(one)
        out.append(one)
    return out


def title(names):
    """What the app calls an import of these: "MyChart.zip", "MyChart.zip and 2 more"."""
    return names[0] + (f" and {len(names) - 1:,} more" if len(names) > 1 else "")


# ---------------------------------------------------------------- the import

def add(db, pid, who, names, folder):
    """The files in folder (taken()'s), named by names, as an import of profile pid, queued: its job's id. who: the
    account's row. Backup where one of them is a phone's backup; Refused in words, with nothing left of it, for whatever stops it."""
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise Refused(NONE_SAID)
    if folder is None:
        raise Refused(UNREAD_SAID)
    up = None
    try:
        with _folder(folder) as at:
            files = [(name, _size(at, n)) for n, name in enumerate(apart(names))]
            for n in range(len(files)):
                with _open(at, n) as f:
                    if phone_backup.is_one(f):
                        raise Backup
            uploads.fits(files)
            need = sum(size for _, size in files)   # each is sealed, then read, and its plain copy gone in between
            if need > (free := _free()):
                raise Refused(uploads.no_room(need, free), 507)
            up = new_upload(db, pid, who["id"])
            for n, (name, _) in enumerate(files):
                with _open(at, n) as f:
                    uploads.add_file(db, pid, up, name, f)
                os.unlink(str(n), dir_fd=at)
        _remove(folder)   # with whatever nobody named
        uploads.finish(db, pid, up)
        with uploads.account_rewrites(who["id"]):   # as routes_uploads.finish_upload: what isn't kept is taken out
            cycle_tracking.strip_uploads(db, pid, up, on=cycle_tracking.is_on(db, pid))
            export.strip_uploads(db, pid, up)
        kept = uploads.info(db, pid, up)
        with dbm.transaction(db):
            dbm.meta_set(db, f"{ADDING}{up}", None)
            activity.log(db, "upload", who, pid, {"upload": up, "files": kept["files"], "bytes": kept["bytes"]})
            return jobs.submit(db, pid, up, who["id"], title=title([name for name, _ in files]))
    except BaseException as e:   # weakened: always raised again, in words where there are some
        full = phone_backup._is_full(e)   # (before what goes makes some room)
        if up is not None:
            _drop(db, pid, up)
        if isinstance(e, uploads.UploadError):
            raise Refused(str(e), e.status) from None
        if full:
            raise Refused(FULL_SAID, 507) from None   # (no figures: what was free then isn't what is now)
        if isinstance(e, OSError):
            log.error("files picked couldn't be added: %s", type(e).__name__)   # never its words: they hold a path
            raise Refused(UNREAD_SAID) from None
        raise


_scanning = threading.Lock()   # held while scanned pages are saved, and while they go


def scan(db, pid, who, pages, title=None, day=None):
    """The scanned pages, as many as the app says there are (pages: those of another scan may be there still), as one document of
    profile pid, titled title and of the paper's day (YYYY-MM-DD; None: today's): {"doc", "title", "import"}.
    Refused in words, with nothing left of it but the pages, for whatever stops it."""
    if type(pages) is not int or pages < 1:
        raise Refused(COUNT_SAID)
    if pages > doc_add.MAX_PAGES:
        raise Refused(f"One document can have at most {doc_add.MAX_PAGES} pages.")
    paper_day(day)
    path = os.path.join(_temporary() or "", SCAN)
    with _scanning:
        up = None
        try:
            with _folder(path) as at:
                files = _pages(at, pages)
                if (need := 2 * sum(size for _, size in files)) > _free():   # (sealed as they are, then as one)
                    raise Refused(SCAN_FULL_SAID, 507)
                up = new_upload(db, pid, who["id"])
                for n, (name, _) in enumerate(files):
                    with _open(at, n) as f:
                        uploads.add_file(db, pid, up, name, f)
            uploads.finish(db, pid, up)
            title = doc_add.titled(title or "") or ("Scanned page" if len(files) == 1 else f"Scan of {len(files)} pages")
            got = doc_add.add(db, pid, who, up, [name for name, _ in files], one=True, paper=(title, day))["added"][0]
        except BaseException as e:   # weakened: always raised again, in words where there are some
            full = phone_backup._is_full(e)
            if up is not None:
                _drop(db, pid, up)
            if dbm.saved.get():   # it's a document by now: main._answered says what's to be said
                raise
            if full:
                raise Refused(SCAN_FULL_SAID, 507) from None
            if isinstance(e, doc_add.Refused) and e.known:
                raise Refused("This scan is here already, so it wasn't saved again.", 409) from None
            if isinstance(e, (doc_add.Refused, uploads.UploadError)):
                raise Refused(str(e), e.status) from None
            if isinstance(e, FileNotFoundError) and up is None:
                raise Refused(NO_PAGES_SAID) from None
            if isinstance(e, OSError):
                log.error("scanned pages couldn't be saved: %s", type(e).__name__)   # never its words: they hold a path
                raise Refused(PAGES_SAID) from None
            raise
        _remove(path)
    with contextlib.suppress(OSError, sqlite3.Error):   # (saved whatever becomes of the note: sweep clears it)
        dbm.meta_set(db, f"{ADDING}{up}", None)
    return {k: got[k] for k in ("doc", "title", "import")}


def paper_day(day):
    """Refused for a paper's day that isn't one, or is still to come; None is no day."""
    if day is None:
        return
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day) or datetime.date.fromisoformat(day).year < 1900:
            raise ValueError
    except ValueError:
        raise Refused(DAY_SAID) from None
    if datetime.date.fromisoformat(day) > clock.today() + datetime.timedelta(1):   # (tomorrow: it may be there already)
        raise Refused(AHEAD_SAID)


def _pages(at, many):
    """[(a page's name, its size)] of the pages in the open folder at: all that's in it, 0, 1, … with none missing, so many."""
    names = os.listdir(at)
    if not names:
        raise Refused(NO_PAGES_SAID)
    if len(names) != many:
        raise Refused(OTHER_PAGES_SAID, 409)
    if set(names) != {str(n) for n in range(len(names))}:
        raise OSError("a page is missing")
    files = [(f"Page {n + 1}", _size(at, n)) for n in range(len(names))]
    uploads.fits(files)
    return files


def scan_done():
    """The person gave the scanned pages up: they go."""
    with _scanning:
        _remove(os.path.join(_temporary() or "", SCAN))


def new_upload(db, pid, uid):
    """An upload with a note of it, so that the next start clears it (sweep) unless it's unnoted by then: its id."""
    with dbm.step(db):
        up = uploads.create(db, pid, uid)
        dbm.meta_set(db, f"{ADDING}{up}", str(pid))
    return up


def unnoted(db, up):
    dbm.meta_set(db, f"{ADDING}{up}", None)


def _free():
    return shutil.disk_usage(config.DATA_DIR).free


def _drop(db, pid, up):
    """The upload gone. On a full phone its row may have no room to change until its files are gone, so they go first then;
    what still can't be done is the next start's (sweep)."""
    for _ in range(2):
        try:
            uploads.discard(db, pid, up)
            return dbm.meta_set(db, f"{ADDING}{up}", None)
        except (OSError, sqlite3.Error, uploads.UploadError) as e:   # (the last: its row was never saved)
            log.error("an upload couldn't be discarded: %s", type(e).__name__)
            uploads._rmtree(uploads.folder(pid, up))


def sweep(db):
    """At a start (uploads.cleanup, before its own): the uploads whose adding a stop cut short, before their import was
    queued. One in use all the same stays (uploads.in_use), and a note that names none is only cleared."""
    for k, pid in db.execute("SELECT k, v FROM meta WHERE k LIKE ?", (ADDING + "%",)).fetchall():
        with contextlib.suppress(uploads.UploadError, ValueError, TypeError, OverflowError):
            uploads.discard(db, int(pid), int(k[len(ADDING):]), asked=True)
        dbm.meta_set(db, k, None)
