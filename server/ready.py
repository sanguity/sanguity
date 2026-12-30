"""Whether this install is ready for 0.5.0, which opens the same database and does none of the start-up repairs: a row
in meta (ROW), removed as a start's repairs begin (begin) and written once all have run (note), so a start that stops
half way, or a backup put back, isn't ready until a start has done them. The rule 0.5.0 follows: no restore is under way
(on_disk), and in the database (read) its schema version is the row's, "by" is FIRST or later, and "owed" is empty.
"left" (what the repairs tried and left as it was) and "background" (work a running app does bit by bit) are never a
reason to refuse.
The row is plain: names of repairs and counts, never what a record holds, nor whose it is."""
import json, os, re, sqlite3

from . import (atrest, config, cycle_tracking, db as dbm, doccat, edits, export, labmap, medications, milestones, profiles,
               records, repairs, settings, settings_import, sync, watch_keys, watch_store)

ROW = "ready_for_0.5.0"
FIRST = "0.4.2"   # the first version that writes the row


def _once(mark, name=None):
    """A repair without a repair_state of its own: owed until its mark is there; name: what it notes in repairs.py."""
    return lambda db: repairs.state(db, {name: lambda: not dbm.meta_get(db, mark)})


def _marked(mark, name=None):
    """... owed while its mark is there."""
    return lambda db: repairs.state(db, {name: lambda: dbm.meta_get(db, mark)})


def _health_data(db):
    """strip_old's, and a restore's cycle records to delete (cycle_tracking.restored): those of a profile whose setting
    can't be read wait, counted by repair_state. One neutral name for both: nothing plain says who tracks their cycle."""
    got = cycle_tracking.repair_state(db)
    return {**got, "owed": got["owed"] or any(not cycle_tracking.unreadable(db, p) for p in cycle_tracking._brought_back(db))}


# each repair, as a person is told it: (the start's steps that do it, as main.lifespan calls them, what says how it stands).
# A step added to the start has its line here, or in tests/test_ready.py with why it's none
REPAIRS = {
    "profile numbers": (["prof.check_folders"], _marked(profiles.UNCOUNTED)),
    "environment settings": (["settings_import.take"], _once(settings_import.MARK)),
    "encryption": (["atrest.seal_everything"], atrest.repair_state),
    "record keys": (["records.backfill_key_hashes", "records.rekey_stamped", "records.merge_copies"], records.repair_state),
    "medication keys": (["medications.rekey_old"], medications.repair_state),
    "lab name matches": (["labmap.scope_old"], labmap.repair_state),
    "lab result keys": (["sync.backfill_keys"], sync.repair_state),
    "records files": (["prof.migrate_files"], profiles.repair_state),
    "lab range limits": (["records.backfill_edges"], _once(records.EDGES, records.EDGES_REPAIR)),
    "settings files": (["settings.migrate_files"], settings.repair_state),
    "watch data": (["watch_store.migrate"], _once(watch_store.TYPED_MARKED, watch_store.REPAIR)),
    "connected sources": (["settings.keep_sources_on"], _once(settings.SOURCES_KEPT)),
    "lab names": (["settings.keep_record_names"], _once(settings.NAMES_KEPT, settings.NAMES_REPAIR)),
    "key documents": (["doccat.move_keydocs"], _marked(doccat.MOVE, doccat.MOVE_REPAIR)),
    "corrections": (["edits.migrate_corrections"], edits.repair_state),
    "milestones": (["milestones.migrate"], milestones.repair_state),
    "uploaded exports": (["export.strip_all"], export.repair_state),
    "uploaded health data": (["cycle_tracking.strip_old", "cycle_tracking.restored"], _health_data),
}

# what a start only reads, repairing nothing an older version left, and couldn't: counted in "left" too, never owed
READ = {"phone upload secrets": watch_keys.repair_state}


def look(db):
    """How the repairs stand, read only: {"schema", "owed": [names], "left": {name: how many}, "background": {"documents":
    those without their hash yet (doc_sha)}}. Asked in the process whose start ran them (repairs.py)."""
    states = {name: state(db) for name, state in [*((n, s) for n, (_, s) in REPAIRS.items()), *READ.items()]}
    return {"schema": db.execute("PRAGMA user_version").fetchone()[0],
            "owed": [n for n, s in states.items() if s["owed"]],
            "left": {n: s["left"] for n, s in states.items() if s["left"]},
            "background": {"documents": db.execute("SELECT COUNT(*) FROM documents WHERE sha IS NULL").fetchone()[0]}}


def begin(db):
    """A start's repairs begin: not known until they have all run."""
    dbm.meta_set(db, ROW, None)


def note(db):
    """The start's repairs have all run: how they stand, written down. A failure leaves no row, and stops no start."""
    try:
        dbm.meta_set(db, ROW, json.dumps({**look(db), "by": _by()}))
    except Exception as e:   # weakened: not known is the safe answer; the type alone, as what it says may be a record's
        print(f"Couldn't work out whether this install is ready for 0.5.0 ({type(e).__name__}).", flush=True)


def _number(v):
    return tuple(map(int, v.split("."))) if isinstance(v, str) and re.fullmatch(r"\d{1,9}\.\d{1,9}\.\d{1,9}", v, re.A) else ()


def _by():
    """This version's number, X.Y.Z; FIRST for a checkout, which has none, or an image built before that release."""
    from . import general
    v = re.match(r"[\d.]*", general.version()["version"] or "")[0]
    return v if _number(v) >= _number(FIRST) else FIRST


def read(db):
    """The row, as the rule above takes it; None where it doesn't say (none, another schema version's, not one of ours)."""
    try:
        row = json.loads(dbm.meta_get(db, ROW) or "null")
        if row["schema"] == db.execute("PRAGMA user_version").fetchone()[0] and _number(row["by"]) >= _number(FIRST) and \
                isinstance(row["owed"], list):
            return row
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        pass
    return None


def on_disk():
    """read() of the database there is, opened read-only (lab_names.connect_readonly): none is made. None
    while a restore is under way or was stopped (backup.UNDER_WAY): what is there may be part of the data."""
    from . import backup, lab_names
    if os.path.lexists(os.path.join(config.DATA_DIR, backup.UNDER_WAY)) or not os.path.isfile(config.DB_PATH):
        return None
    try:
        db = lab_names.connect_readonly()
    except sqlite3.Error:
        return None
    try:
        return read(db)
    finally:
        db.close()


def words(row, counts=False):
    """The one line for a person; counts: with what was left as it was."""
    if row is None:
        return "Ready for 0.5.0: not known: start this version once"
    said = "Ready for 0.5.0: " + (f"no: {', '.join(row['owed'])}" if row["owed"] else "yes")
    left = ", ".join(f"{name} ({n})" for name, n in sorted((row.get("left") or {}).items())) if counts else ""
    return said + (f". Left as they were: {left}" if left else "")
