"""The phone app's export of one profile: everything in it as one zip, Export everything's own (export.py), made for the save
sheet. In phone mode only; routes_phone_more.py answers with what's here.

The file is plain on purpose, for whoever the person gives it to. So it's there as short as can be: made in FOLDER of the
temporary folder, one at a time, read back whole, and only then given its name; deleted once the app says it's done with it
(done), when its profile is removed, before the next is made, and at each start (clear), whatever a stop left. It's written
as it's packed, so photos and files are never in memory together.

Damaged records are exported as far as they can be read, unlike in a backup, which is all or nothing. Where the database
isn't sound, something of the profile doesn't open or packing it fails, what can be read is taken out row by row into a
database of its own in FOLDER (phone_damage.Rescue), its fields sealed as they are, and the export is made of that; a file
that can't be read is left out. Whatever is missing is said, in the answer and in the zip's README: which kinds of thing,
and, where the damage doesn't show what was lost, that something may be.

The zip's README is for whoever gets the file: how to open it on a phone of their own, and what in it can be read without the
app (readme). A person renamed since is named in it as now, also in the log of what was done.

Nothing here logs or answers a name of the records, a value or a path, but for the export's own name.
"""
import contextlib, logging, os, shutil, sqlite3, tempfile, threading, zipfile

from . import crypto, export, insurance, med_reminders, phone, phone_backup, phone_damage, phone_more, settings, watch_store
from .phone_backup import NoRoom, Refused
from .phone_damage import ERRORS, Stopped, WATCH, file_opens

FOLDER = "export"
PART, RESCUED = "making", "read.db"   # in it until the file has its name
BUSY_SAID = "An export is already being made."
STOPPED_SAID = "The export was stopped."
NOT_WHOLE_SAID = "The export didn't come out right, so it wasn't saved. Try again."
NONE_SAID = "These records couldn't be saved in a file. A backup you saved before may still have them."
LOST_SAID = "Some of this couldn't be read, so it isn't in the file: {}."
MAY_SAID = "Some records may be missing from the file: part of what this phone keeps is damaged, and it doesn't show what was there."
UNPLACED_SAID = ("1 of the added files is left out, as it isn't sure whose it is: part of what this phone keeps is damaged. It's still on this phone.",
                 "{:,} of the added files are left out, as it isn't sure whose they are: part of what this phone keeps is damaged. They're still on this phone.")
TOO_SAID = " Other things may be missing too."
# what's said of a table with rows that couldn't be read; of any other with something of the person's, OTHER
KINDS = {"events": "records (visits, reports and the like)", "series": "lab results", "results": "lab results",
         "imports": "where records came from, problems, payments and family history", "documents": "documents", "doc_catalog": "documents' details",
         "doc_tags": "documents' details", "uploads": "added files",
         "journal": "journal entries", "journal_photos": "photos", "med_reminders": "medication reminders", "med_doses": "logged doses",
         "med_entries": "medications you added or changed", "med_supply": "supply settings", "edits": "corrections", "same_results": "corrections",
         "labmaps": "lab names you matched", "csv_maps": "spreadsheet columns you matched", "unit_choices": "units you chose",
         "look_marks": "answers you gave", "doc_links": "links between documents and records",
         "settings": "settings", "activity": "the activity log", WATCH: "watch and phone data"}
OTHER = "other things you added"
log = logging.getLogger("sanguity")

_lock = threading.Lock()
_now = None   # the export being made, or waiting for the app: {"pid", "ready", "stop"}


def _folder():
    return os.path.join(tempfile.gettempdir(), FOLDER)


def clear():
    """At a start, and before the next: whatever is there goes."""
    global _now
    with _lock:
        _now = None
        _empty()


def _empty():
    with contextlib.suppress(FileNotFoundError):   # no temporary folder can be written to
        shutil.rmtree(_folder(), ignore_errors=True)


def done(pid):
    """The app is finished with this profile's export, or it's stopped, or its profile is gone: it's deleted. Another's stays."""
    global _now
    with _lock:
        if _now is None or _now["pid"] != pid:
            return
        if _now["ready"]:
            _now = None
            _empty()
        else:
            _now["stop"] = True   # whoever makes it clears it


class _Lost:
    """What couldn't be read: tables with some of the profile's rows; how many files; may: whether there may be more that the
    damage doesn't show; unplaced: how many added files can't be told whose they are (jobs.placed)."""
    def __init__(self, tables=(), may=False):
        self.tables, self.files, self.may, self.unplaced = set(tables), 0, may, 0

    def said(self):
        """In words, None for nothing."""
        names = {KINDS.get(t, OTHER) for t in self.tables if t in KINDS or t in phone_more.IN_ALSO}   # (of any other nothing is the person's)
        kinds = [k for k in (*dict.fromkeys(KINDS.values()), OTHER) if k in names]
        kinds += [f"{self.files:,} file{'' if self.files == 1 else 's'}"] * bool(self.files)
        said = LOST_SAID.format(_listed(kinds)) + TOO_SAID * self.may if kinds else MAY_SAID if self.may else None
        return " ".join(filter(None, (said, UNPLACED_SAID[self.unplaced > 1].format(self.unplaced) if self.unplaced else None))) or None


def make(db, pid, s):
    """{"path": the file's place in the temporary folder, "name", "said": what couldn't be read, or null}. Whatever stops it,
    nothing of it is left."""
    global _now
    with _lock:
        if _now is not None and not _now["ready"]:
            raise Refused(409, BUSY_SAID)
        _now = mine = {"pid": pid, "ready": False, "stop": False}
        _empty()
    need, name, said, error = None, None, None, None
    try:
        need, free = _needed(db, pid), phone_backup._free()
        if free < need:
            raise NoRoom(need, free)
        name, said = _written(db, pid, s, mine)
    except (NoRoom, Refused) as e:
        error = e
    except Stopped:
        error = Refused(409, STOPPED_SAID)
    except (*ERRORS, MemoryError) as e:
        error = _why(e, need)   # raised below, so e, whose words may hold a path, isn't kept behind it
    finally:
        with _lock:
            whole = name is not None and not mine["stop"]   # (removing its profile stops it: done)
            if whole:
                mine["ready"] = True
            else:
                _now = None
                _empty()
    if error is None and not whole:
        error = Refused(409, STOPPED_SAID)
    if error:
        raise error
    return {"path": f"{FOLDER}/{name}", "name": name, "said": said}


def _why(e, need):
    if phone_backup._is_full(e):
        free = None
        with contextlib.suppress(OSError):
            free = phone_backup._free()
        return NoRoom(need, free)
    log.error("the phone's export failed: %s", type(e).__name__)   # its words may hold a path
    if isinstance(e, sqlite3.DatabaseError) and not phone_damage.passing(e):   # not even the list of its tables can be read
        return Refused(409, NONE_SAID)
    return Refused(500, NOT_WHOLE_SAID)


def _needed(db, pid):
    """The room an export needs at most: the profile's files, and the database twice, for its records and for what's read of
    a damaged one."""
    from . import config, profiles
    size = 0
    for folder, _, names in os.walk(profiles.profile_dir(pid)):
        for n in names:
            with contextlib.suppress(OSError):
                size += os.path.getsize(os.path.join(folder, n))
    return size + 2 * sum(phone._size(config.DB_PATH + end) for end in ("", "-wal"))


def _written(db, pid, s, mine):
    """The file whole in FOLDER: (its name, what's said of what couldn't be read, None for nothing)."""
    folder = _folder()
    os.makedirs(folder, mode=0o700)   # one still there couldn't be cleared: an error
    sound, lost = _faults(db, pid)
    if sound:
        try:
            return _packed(db, pid, s, mine, folder, lost), lost.said()
        except ERRORS as e:
            if phone_damage.passing(e):
                raise
            log.error("the phone's export goes on with what can be read: %s", type(e).__name__)
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(folder, PART))
    path = os.path.join(folder, RESCUED)
    with phone_damage.readable(db, pid, path, lambda: mine["stop"]) as (to, got):
        lost = _Lost(lost.tables | got.lost, lost.may or got.unsure)
        try:
            name = _packed(to, pid, s, mine, folder, lost, damaged=True, again=sound)
        except ERRORS as e:
            if phone_damage.passing(e):
                raise
            log.error("the phone's export failed: %s", type(e).__name__)
            name = None
    if name is None:   # (raised here, so what stopped it isn't kept behind it)
        raise Refused(409, NONE_SAID)
    os.remove(path)
    return name, lost.said()


def _listed(xs):
    return "".join(xs) if len(xs) < 2 else f"{', '.join(xs[:-1])}{',' if any(', ' in x for x in xs) else ''} and {xs[-1]}"


def _faults(db, pid):
    """(whether there's no fault, what's known to be missing), before anything is packed. With an index that doesn't match its
    table the rows are read from the table alone: all of them, unless the index has some that the table lost, now or before a
    start made it again (phone_damage.note)."""
    was, unsure = {}, set()
    try:
        was, unsure = phone_damage.noted(db)
        if (wrong := phone._wrong_indexes(db)) is not None:
            left = phone_damage.left_out(db, wrong) if wrong else None
            gone, more = (left.tables, left.unsure) if left else ({}, False)
            tables = phone_damage.unread(db, pid)
            return not wrong and not tables, _Lost(was.get(pid, set()) | gone.get(pid, set()) | tables & {WATCH}, more or pid in unsure)   # (the tables' own are the rescue's to say)
    except sqlite3.DatabaseError as e:
        if phone_damage.passing(e):
            raise
    return False, _Lost(was.get(pid, ()), may=True)


def _packed(db, pid, s, mine, folder, lost, damaged=False, again=False):
    """The zip at its name in folder, written as it's packed and read back; its name. Files that aren't there, or aren't sealed,
    are counted in lost and left out, and so are, of damaged records, those that can't be read: each is read first then. again:
    the whole of it couldn't be packed, so if nothing is found that couldn't be read, something may be missing."""
    now, watch = settings.local_now(db, s["id"]), True
    if damaged:
        try:
            if not watch_store.whole(db, pid):   # (what can be read of it goes in)
                lost.tables.add(WATCH)
        except ERRORS:
            watch = False
            lost.tables.add(WATCH)
    passed = []   # what those readers leave out on a phone though it opens: it isn't what such a row or setting is
    med_reminders.listing(db, pid, damaged=passed)
    lost.tables |= ({"med_reminders"} if passed else set()) | ({"settings"} if phone_more.shut(db, pid) else set())
    p = export.plan(db, pid, cycle=True, activity=True, reader=s["id"], watch=watch)
    _without_unread(db, pid, p, lost, mine, damaged)
    lost.may = lost.may or again and lost.said() is None
    lost.unplaced = p["unplaced"] + (p["jobless"] if damaged or not phone.may_clear() else 0)   # (on a sound phone: files that are being added now)
    p["incomplete"] = lost.said()
    p["readme"] = lambda now, names, gone: readme(p, now, names, gone)
    for e in p["activity"]:
        if e["action"] == "rename":   # (its detail is the names the person had)
            e["detail"] = {}
    part, name = os.path.join(folder, PART), export.filename(p["name"], now)
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        with contextlib.closing(export.stream(p, s["username"], now, uid=s["id"])) as pieces:
            for piece in pieces:
                f.write(piece)
                if mine["stop"]:
                    raise Stopped
        p.clear()
        f.flush()
        with zipfile.ZipFile(part) as z:
            for i in z.infolist():   # each entry by its own checksum
                with z.open(i) as entry:
                    while entry.read(1 << 20):
                        if mine["stop"]:
                            raise Stopped
        crypto.replace_synced(f, part, os.path.join(folder, name))
    return name


# what opens without the app, by its folder in the zip
READABLE = (("documents/", "the documents: letters, reports and photos, each in a folder of its own"),
            ("journal/photos/", "the photos in the journal"),
            ("insurance/", "the photos of the insurance cards"),
            ("uploads/", "the files that were added, as they came"))
FOR_THE_APP = (("data.json", "the records, doses, reminders and notes"), ("settings.json", "the settings"),
               ("watch/", "watch and phone data"), ("cycle/", "cycle records"), ("activity.json", "what was done in the app, and when"))


ON_A_SERVER = """On a Sanguity server

  For whoever runs one, to load all of this into an empty profile, or in place of one's records:
  python -m server.manage create-profile "Name" USERNAME      (prints the new profile's number)
  python -m server.manage import PROFILE_NUMBER /path/to/this.zip
  In Docker, copy this zip to the backups folder first, and give its place in the container:
  docker compose exec app python -m server.manage import PROFILE_NUMBER /backups/THIS.zip"""


def readme(p, now, names, gone):
    """The zip's README.txt, for a person with a phone. names: what's in the zip; gone: how many files its records name that
    weren't there. Its first line is what reads an export back (importers/sanguity.py _whose)."""
    def listed(parts):
        return "\n".join(f"  {at:<18} {what}" for at, what in parts if any(n.startswith(at) for n in names))
    files, left = listed(READABLE), p.get("left") or 0
    missing = [f"This export isn't complete. {p['incomplete']}"] if p.get("incomplete") else []
    missing += [f"{gone:,} file{' that belongs' if gone == 1 else 's that belong'} to these records couldn't be found, so {'it isn' if gone == 1 else 'they aren'}'t in it."] * bool(gone and not missing)   # (told there already)
    missing += [f"{left:,} value{'' if left == 1 else 's'} couldn't be read, so {'it isn' if left == 1 else 'they aren'}'t in it."] * bool(left)
    return "\n\n".join(x for x in (
        f"Sanguity export: {p['name']}\nMade on a phone on {now:%Y-%m-%d} at {now:%H:%M}.",
        "This file holds someone's health records, and anyone who has it can read them. Keep it somewhere private,\n"
        "and delete copies you no longer need.",
        *missing,
        "To open it on another phone\n\n"
        "  Install Sanguity, make a person, tap Add records and choose this file.\n"
        "  Choose the zip file itself, not one of the files in it. Sanguity shows what's in it before anything is saved.",
        "Without the app\n\n" + (f"  Open the zip file on a computer or in your phone's files. These can be read there:\n\n{files}" if files else
                                  "  There are no documents or photos in this file, so there's little in it to read without Sanguity."),
        f"The rest is for Sanguity to read:\n\n{listed(FOR_THE_APP)}", ON_A_SERVER) if x) + "\n"


# ---------------------------------------------------------------- what can still be read

def _without_unread(db, pid, p, lost, mine, read):
    """Leave out of the export's plan p each file that isn't there or isn't sealed, or, where read, that can't be read to its end,
    counted once however many records name it. An ECG's samples are always read: the export passes over one it can't."""
    bad = {}

    def fine(path, read=read):
        if path not in bad:
            bad[path] = not (file_opens(path, lambda: mine["stop"]) if read else crypto.file_is_encrypted(path))
        return not bad[path]
    for doc, (path, ext) in list(p["docs"].items()):
        if not fine(path):
            if os.path.isfile(path):   # (one that isn't there the export says of its records itself)
                del p["docs"][doc]
        elif ext in export.prof.HTML_DOCS:   # the pictures it shows come with it; the page stays without a bad one
            for rel in export._parts(path):
                fine(os.path.join(os.path.dirname(path), *rel.split("/")))
    for key, at in (("uploads", 2), ("photos", 2), ("cards", 1)):
        p[key] = [x for x in p.get(key) or [] if fine(x[at])]
    for r in insurance._rows(db, pid):   # (a card's photo that isn't there isn't among the cards)
        for side in insurance.SIDES:
            if r[side]:
                fine(insurance._path(pid, r[side]))
    p["waves"] = {k: path for k, path in (p.get("waves") or {}).items() if fine(path, True)}
    p["without"] = {path for path, is_bad in bad.items() if is_bad}
    lost.files += len(p["without"])
