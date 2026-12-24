"""Whether the app can show what a file holds, asked before anything of it is kept (phone mode only; jobs.py and
phone_review.py ask). Two layers:

  tidy(data)              the shape of what the records and the pages take apart: a field worked out as the records are put
                          together is dropped, as every version works it out again, and one of another shape than an
                          importer gives refuses the file
  aside(db)               where a review tries it: in a copy of the database
  shown(db, pid, uid)     and whatever that doesn't think of: the profile's records, its Timeline with each new record's
                          page, its Labs and its Medications with theirs, and its reminders are built once, as saved, before that's committed. What fails there refuses the file

A file that's refused is said to be (CANT), with none of its words. The database's own trouble isn't the file's: it's raised
as it is. Nor is a fault that was there before the file (refused). A line of a medication's schedule that couldn't be read by then
is left out, as it is on each page: else no fault of the file's could be told, nor what it changes about the medications.
"""
import contextlib, json, sqlite3

from . import db as dbm, export, labmap, phone_labs, phone_meds, phone_reminders, phone_timeline, preview, records
from .labmap import WORKED_OUT

CANT = "This file holds something Sanguity can't show, so nothing was saved."


class Unshown(Exception):
    """The file holds something that can't be shown."""


# ---------------------------------------------------------------- shapes

def _text(v):
    return isinstance(v, str)


def _whole(v):
    return isinstance(v, int)


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _plain(v):
    return not isinstance(v, (dict, list))


def _object(v):
    return isinstance(v, dict)


def _flat(v):
    """An object of plain values, and lists of them (a claim line's reasons, a message's files)."""
    return isinstance(v, dict) and all(_plain(x) or isinstance(x, list) and all(map(_plain, x)) for x in v.values())


def _list(of):
    return lambda v: isinstance(v, list) and all(map(of, v))


def _ids(v):
    """The lab events a lab day lists: more than MOST_IDS is no day's."""
    return isinstance(v, list) and len(v) <= MOST_IDS and all(map(_whole, v))


def _point(v):
    """[time, number or None, ...]."""
    return isinstance(v, list) and len(v) > 1 and _text(v[0]) and (v[1] is None or _number(v[1])) and all(map(_plain, v))


def _said(v):
    """A result in words: [time, words, ...]."""
    return isinstance(v, list) and len(v) > 1 and _text(v[0]) and all(map(_plain, v))


MOST_IDS = 10_000

# what each part's fields are, where one is there: any other holds nothing below it (_plain), or is left out
EVENT = {"id": _whole, "t": _text, "k": _text, "title": _text, "sub": _text, "src": _text, "key": _text, "end": _text, "abn": _whole, "hidden": _whole,
         "ver": _object}
DETAIL = {"type": _text, "rows": _list(_list(_plain)), "ids": _ids, "keys": _list(_text), "dx": lambda v: _text(v) or _list(_text)(v), "comments": _list(_text),
          "procs": _list(_text), "denied": _list(_text), "report": _list(_list(_plain)), "lines": _list(_flat), "messages": _list(_flat),
          "coverage": _flat, "original": _flat, "visit": _flat, "scan": _object, "fixed": _object}
SERIES = {"name": _text, "unit": _text, "panel": _text, "loinc": _text, "key": _text, "pts": _list(_point), "txt": _list(_said)}
WEIGHT = _point
# worked out as the records are put together, whatever a file says of them; no importer gives them
_EVENT_MADE = {"folded", "orig", "synthetic", "doc", "keyDoc", "edited", "imp_label"}
_DETAIL_MADE = {"series", "same", "merged", "rowsFrom"}
_SERIES_MADE = {*WORKED_OUT, "watch", "editedDay"}
_MADE = {"medications", "labNames", "hiddenMeds", "hiddenFamily", "edits", "same", "possible", "oop"}


def _fits(x, fields, made):
    """x without what's worked out and what holds more than a field of that name does in any file. Raises Unshown for a field
    the app reads that has another shape than it reads."""
    for k in [k for k, v in x.items() if k in made or k.startswith("_") or k not in fields and k != "imp" and not _plain(v)]:
        del x[k]
    if any(v is not None and k in fields and not fields[k](v) for k, v in x.items()):
        raise Unshown
    return x


def tidy(data):
    """The records a reader gave (importers.check's shape), in place: worked-out fields dropped. Raises Unshown."""
    for k in [k for k in data if k in _MADE or k.startswith("_")]:
        del data[k]
    for e in data["events"]:
        _fits(e, EVENT, _EVENT_MADE)
        if e.get("t") is None or e.get("k") is None:
            raise Unshown
    for d in data["details"].values():
        if d is not None:
            _fits(d, DETAIL, _DETAIL_MADE)
    for s in data["labs"]:
        _fits(s, SERIES, _SERIES_MADE)
    if not all(map(WEIGHT, data.get("clinicWeights") or [])) or not _list(_flat)(data["costs"]):
        raise Unshown
    lists = preview._meta_lists(data)
    if not all(isinstance(x, dict) for path, xs in lists.items() if path != "clinicWeights" for x in xs):
        raise Unshown
    if isinstance(data.get("watch"), dict):
        data["watch"].pop("med_doses", None)   # (only the watch receiver writes them, never a file)
    return data


# ---------------------------------------------------------------- built once

@contextlib.contextmanager
def aside(db):
    """The database to try a file in for its review: a copy, so that no one's write waits while the pages are built; db itself
    where there's no room for one."""
    try:
        copy = dbm.copied(db)
    except (sqlite3.OperationalError, MemoryError):
        copy = None
    try:
        yield copy or db
    finally:
        if copy:
            copy.close()


@contextlib.contextmanager
def _files_fault():
    """What fails inside is the file's fault (Unshown), but for the database's own trouble."""
    try:
        yield
    except (sqlite3.OperationalError, OSError, MemoryError, Unshown):
        raise
    except Exception as e:   # weakened: whatever kind of error it is, the file can't be shown: it's refused and said, never saved
        raise Unshown from e


def shown(db, pid, uid, since=None):
    """Build all of it, inside or outside a transaction, and return the records as served ({} for none). uid: the
    profile's owner. since: only the records with a higher event id have a page of their own built. Raises what fails."""
    with contextlib.closing(dbm.connect()) as before:   # (as it is without the open transaction)
        lost = phone_reminders.lines_unread(before, pid)
    with records.once(db):
        phone_timeline.timeline(db, pid, uid)
        phone_labs.labs(db, pid, uid)
        phone_meds.listing(db, pid, uid)
        phone_reminders.sound(db, pid, uid, lost)
        data = json.loads(records.served(db, pid) or b"{}")
        phone_timeline.sound(db, pid, uid, [e["id"] for e in data.get("events") or [] if since is None or e["id"] > since])
        phone_labs.sound(db, pid, uid)
        phone_meds.sound(db, pid, uid)
        return data


def last_event(db):
    return db.execute("SELECT IFNULL(MAX(id), 0) FROM events").fetchone()[0]


def saved(db, pid, uid, since):
    """shown(), of a file's records as they've just been written in the open transaction. Raises Unshown where they can't be
    shown and could be before. Where they couldn't be before, the records alone, for the review to say what changes."""
    try:
        with _files_fault():
            return shown(db, pid, uid, since)
    except Unshown:
        if _was_sound(pid, uid):
            raise
    with _files_fault(), records.once(db):
        return json.loads(records.served(db, pid) or b"{}")


def tried(db, pid, uid, name, data, dups):
    """In a transaction that's undone after: a file's records stored as jobs._save stores them, and shown()'s of that."""
    since = last_event(db)
    with _files_fault():
        iid = records.store(db, pid, preview.trim(data, dups), "upload", fmt=name)
        if export.brings(data):
            labmap.from_export(db, pid, data)
        if preview.changes(dups):
            preview.change(db, pid, iid, data, dups, lambda url: None)
        if preview.updates(dups):
            preview.update(db, pid, iid, data, dups)
    return saved(db, pid, uid, since)


def _was_sound(pid, uid):
    """Whether the profile could be shown as it was before the open transaction: else a file isn't to blame."""
    other = dbm.connect()
    try:
        with _files_fault():
            shown(other, pid, uid)
        return True
    except Unshown:
        return False
    finally:
        other.close()
