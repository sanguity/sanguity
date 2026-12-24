"""What an import changed of a profile's corrections, same-result decisions and marks (phone mode), so its Undo puts them
back as they were (history.undo): on records that were there before it too.

keep(), as an import is saved, compares the tables they're in with how they were before it (before()) and notes, with the
import (imports.note, sealed, gone with it): each row it brought, by id, and each row of the person's that it put another
in place of, whole. take_back(), as it's undone, deletes the first and puts back the second. What the person has changed or
decided again since is theirs, and stays. The matches and choices made at the review itself note their import, and are
forgotten as ever (labmap.forget, look.forget).
"""
import hashlib, json

from . import atrest, crypto, labmap, records

# the tables, each with the column that a profile has one row of ("": it may have more)
TABLES = {"edits": "", "same_results": "pair", "cost_marks": "target", "look_marks": "", "labmaps": "lookup",
          "csv_maps": "lookup", "unit_choices": "lookup", "labmap_changes": ""}
AT_REVIEW = ("labmaps", "csv_maps", "unit_choices")   # with an import_id, and changed in place when changed
LOOSE = ("used", "import_id")   # what may differ in a row that's still as it was: an import read with it, its own undone


def before(db, pid):
    """The rows as they are: {table: {id: row}}."""
    return {t: {r["id"]: dict(r) for r in db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (pid,))} for t in TABLES}


def _sealed(table):
    return {col for t, _, col in atrest.FIELDS if t == table}


def _opened(table, row):
    sealed = _sealed(table)
    return {k: crypto.dec(v) if k in sealed and v is not None else v for k, v in row.items()}


def _print(table, row):
    """What tells whether a row is still as it was, whatever key it's sealed under."""
    said = {k: v for k, v in _opened(table, row).items() if k not in LOOSE}
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode("utf-8", "surrogatepass")).hexdigest()


def _changed(table, was, now):
    if now is None or {**was, "used": None} == {**now, "used": None}:
        return now is None
    return _print(table, was) != _print(table, now)


def keep(db, pid, iid, was):
    """In import iid's own transaction, once all of it is saved: note what it changed since was (before())."""
    now, brought, replaced = before(db, pid), {}, []
    for t, one in TABLES.items():
        new = [r for i, r in now[t].items() if i not in was[t] and not (t in AT_REVIEW and r["import_id"] == iid)]
        if new:
            brought[t] = [[r["id"], _print(t, r)] for r in new]
        by = {r[one]: r for r in now[t].values()} if one else {}
        for i, r in was[t].items() if one else ():
            if _changed(t, r, now[t].get(i)) and r[one] in by:
                replaced.append([t, _opened(t, r), _print(t, by[r[one]])])
    if brought or replaced:
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({"brought": brought, "replaced": replaced}), iid))


def _note(db, iid):
    r = db.execute("SELECT note FROM imports WHERE id=? AND origin='upload'", (iid,)).fetchone()
    return (records._dec(r["note"]) if r and r["note"] else None) or {}


def corrects(db, iid):
    """Whether import iid brought corrections: undoing one may rename a medication back (medications.follow)."""
    return bool(_note(db, iid).get("brought", {}).get("edits"))


def take_back(db, pid, iid):
    """In import iid's Undo, before its rows go and its review's choices are forgotten."""
    note = _note(db, iid)
    if not note:
        return
    for t, row, left in note["replaced"]:
        if not (one := TABLES.get(t)):
            continue
        now = db.execute(f"SELECT * FROM {t} WHERE profile_id=? AND {one}=?", (pid, row[one])).fetchone()
        if now is not None and _print(t, dict(now)) == left:
            db.execute(f"DELETE FROM {t} WHERE id=?", (now["id"],))
            _put(db, pid, t, row)
    for t, rows in note["brought"].items():
        for i, left in rows if t in TABLES else ():
            now = db.execute(f"SELECT * FROM {t} WHERE id=? AND profile_id=?", (i, pid)).fetchone()
            if now is not None and (t not in AT_REVIEW or _print(t, dict(now)) == left):
                db.execute(f"DELETE FROM {t} WHERE id=?", (i,))
    labmap._settled(db, pid)


def _put(db, pid, table, row):
    """The person's row again, sealed anew, under its own id unless that's another's; the import it was made at the review
    of only while it's there."""
    sealed, columns = _sealed(table), [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
    row = {k: crypto.enc(v) if k in sealed and v is not None else v for k, v in row.items() if k in columns}
    row["profile_id"] = pid
    if db.execute(f"SELECT 1 FROM {table} WHERE id=?", (row["id"],)).fetchone():
        del row["id"]
    if row.get("import_id") and not db.execute("SELECT 1 FROM imports WHERE id=?", (row["import_id"],)).fetchone():
        row["import_id"] = None
    db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
