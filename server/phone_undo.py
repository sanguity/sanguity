"""What an import changed of a profile's corrections, same-result decisions and marks (phone mode), so its Undo puts them
back as they were (history.undo): on records that were there before it too.

keep(), as an import is saved, compares the tables they're in with how they were before it (before()) and notes, with the
import (imports.note, sealed, gone with it): each row it brought, by its print, and each row of the person's that it put
another in place of, whole. take_back(), as it's undone, deletes the first and puts back the second, each only while it's
still as the import left it: what the person has changed or decided again since is theirs, and stays. Where a later import
has replaced it in turn, what was there before goes to that import's note, for its own undo, so any order ends the same.
The matches and choices made at the review itself note their import, and are forgotten as ever (labmap.forget, look.forget).
"""
import hashlib, json, sqlite3

from . import atrest, crypto, labmap, records

# the tables, each with the column that a profile has one row of ("": it may have more)
TABLES = {"edits": "", "same_results": "pair", "cost_marks": "target", "look_marks": "", "labmaps": "lookup",
          "csv_maps": "lookup", "unit_choices": "lookup", "labmap_changes": ""}
AT_REVIEW = ("labmaps", "csv_maps", "unit_choices")   # with an import_id, and changed in place when changed
# what may differ in a row that's still as it was: the app changes these by itself
LOOSE = ("id",                         # a row put back gets another where its own is taken, and one gone may leave its to the next
         "used",                       # set when an import is read with it
         "import_id",                  # emptied when that import is undone
         "created_by", "changed_by")   # emptied when that account is removed
# what's kept by a medication's name, and where
BY_MED = {"med_reminders": "med", "med_doses": "med", "med_entries": "key", "med_supply": "med", "journal": "med"}


def rows(db, pid):
    """The rows as they are: {table: {id: row}}."""
    return {t: {r["id"]: dict(r) for r in db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (pid,))} for t in TABLES}


def before(db, pid):
    """For keep(): how things are, as an import's transaction starts."""
    return rows(db, pid), {t: db.execute(f"SELECT IFNULL(MAX(id), 0) FROM {t}").fetchone()[0] for t in BY_MED}


def _sealed(table):
    return {col for t, _, col in atrest.FIELDS if t == table}


def _opened(table, row):
    sealed = _sealed(table)
    return {k: crypto.dec(v) if k in sealed and v is not None else v for k, v in row.items()}


def _print(opened):
    """What tells whether a row (_opened) is still as it was, whatever its id and whatever key it's sealed under."""
    said = {k: v for k, v in opened.items() if k not in LOOSE}
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode("utf-8", "surrogatepass")).hexdigest()


def keep(db, pid, iid, was):
    """In import iid's own transaction, once all of it is saved: note what it changed since was (before())."""
    (was, tops), brought, replaced, renamed = was, {}, [], set()
    for t, now in rows(db, pid).items():
        one = TABLES[t]
        had = {r[one or "id"]: r for r in was[t].values()}
        for r in now.values():
            old = had.get(r[one or "id"])
            if old is not None and {**old, "used": None} == {**r, "used": None}:
                continue
            new = _opened(t, r)
            if old is None:
                if not (t in AT_REVIEW and r["import_id"] == iid):
                    brought.setdefault(t, []).append(_print(new))
                    if t == "edits" and r["action"] == "rename":
                        renamed.add(json.loads(new["value"])["title"])
            elif one and _print(old := _opened(t, old)) != _print(new):
                replaced.append([t, old, _print(new)])
    if brought or replaced:
        note = {"brought": brought, "replaced": replaced, **({"hung": _hung(db, pid, renamed, tops)} if renamed else {})}
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc(note), iid))


def _hung(db, pid, titles, tops):
    """{table: ids} of what was kept by one of these medications' names already, before the import (tops) that gives the
    name to another."""
    from . import medications
    keys, out = {medications.med_key(x) for x in titles}, {}
    for t, field in BY_MED.items():
        for i, body in db.execute(f"SELECT id, body FROM {t} WHERE profile_id=? AND id<=?", (pid, tops[t])):
            of = records._dec(body).get(field)
            if of and (medications.med_key(of) if t == "journal" else of) in keys:
                out.setdefault(t, []).append(i)
    return out


def _note(db, iid):
    """Import iid's note, less whatever in it isn't as keep() writes it (a backup restored may hold anything)."""
    r = db.execute("SELECT note FROM imports WHERE id=? AND origin='upload'", (iid,)).fetchone()
    try:
        note = records._dec(r["note"]) if r and r["note"] else None
    except (ValueError, RecursionError, crypto.KeyError_):
        note = None
    note = note if isinstance(note, dict) else {}
    part = {k: v if isinstance(v := note.get(k), kind) else kind() for k, kind in (("brought", dict), ("replaced", list), ("hung", dict))}
    return {"brought": {t: [p for p in v if isinstance(p, str)] for t, v in part["brought"].items() if t in TABLES and isinstance(v, list)},
            "replaced": [x for x in part["replaced"] if isinstance(x, list) and len(x) == 3 and isinstance(x[0], str) and TABLES.get(x[0])
                         and isinstance(x[1], dict) and isinstance(x[2], str)],
            "hung": {t: v for t, v in part["hung"].items() if isinstance(v, list)} if "hung" in note else None}


def hung(db, iid):
    """None unless import iid's corrections renamed a medication; else {table: ids} of what was kept by its new name before
    them, which stays there when the name goes (medications.follow's leave)."""
    return _note(db, iid)["hung"]


def take_back(db, pid, iid):
    """In import iid's Undo, before its rows go and its review's choices are forgotten."""
    note, now, moved = _note(db, iid), {}, set()
    others = {i: _note(db, i) for (i,) in db.execute(
        "SELECT id FROM imports WHERE profile_id=? AND id<>? AND note IS NOT NULL AND origin='upload'", (pid, iid)).fetchall()}

    def there(t, left):
        """The id of a row of t that's still as import iid left it, each told once, or None."""
        if t not in now:
            now[t] = {}
            for r in db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (pid,)):
                now[t].setdefault(_print(_opened(t, dict(r))), []).append(r["id"])
        return now[t][left].pop() if now[t].get(left) else None

    def hand_on(t, is_it, row):
        """What a later import replaced, where it's import iid's: row in its place, or nothing (None)."""
        for i, other in others.items():
            for x in [x for x in other["replaced"] if x[0] == t and is_it(x[1])]:
                if row is None:
                    other["replaced"].remove(x)
                    other["brought"].setdefault(t, []).append(x[2])
                else:
                    x[1] = row
                moved.add(i)

    for t, row, left in note["replaced"]:
        if (i := there(t, left)) is not None:
            _put(db, pid, t, row, i)
        else:
            hand_on(t, lambda held: _print(held) == left, row)
    for t, lefts in note["brought"].items():
        for left in lefts:
            if (i := there(t, left)) is not None:
                db.execute(f"DELETE FROM {t} WHERE id=?", (i,))
            else:
                hand_on(t, lambda held: _print(held) == left, None)
    for t in AT_REVIEW:   # what labmap.forget and look.forget would, were it there
        hand_on(t, lambda held: held.get("import_id") == iid and not held.get("used") and not (t == "labmaps" and held.get("changed")), None)
    for i in moved:
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({k: v for k, v in others[i].items() if v is not None}), i))
    if note["brought"] or note["replaced"]:
        labmap._settled(db, pid)


def _put(db, pid, table, row, instead):
    """The person's row again in place of the one with id instead, sealed anew, under its own id unless that's another's;
    the import and the accounts it names only while they're there. One the table won't take is left out, and instead stays."""
    sealed, columns = _sealed(table), [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
    db.execute("SAVEPOINT put_back")
    try:
        db.execute(f"DELETE FROM {table} WHERE id=?", (instead,))
        row = {k: crypto.enc(v) if k in sealed and isinstance(v, str) else v for k, v in row.items() if k in columns}
        row["profile_id"] = pid
        if db.execute(f"SELECT 1 FROM {table} WHERE id=?", (row.get("id"),)).fetchone():
            del row["id"]
        for col, of in (("import_id", "imports"), ("created_by", "users"), ("changed_by", "users")):
            if row.get(col) is not None and not db.execute(f"SELECT 1 FROM {of} WHERE id=?", (row[col],)).fetchone():
                row[col] = None
        db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
    except (sqlite3.IntegrityError, sqlite3.InterfaceError, sqlite3.ProgrammingError, OverflowError):
        db.execute("ROLLBACK TO put_back")
    db.execute("RELEASE put_back")


# ---------------------------------------------------------------- what it leaves, in words

STAYING = (("reminders", "medication reminder", "medication reminders"), ("journal", "journal entry", "journal entries"),   # reminders
           ("photos", "photo", "photos"), ("doses", "logged dose", "logged doses"),                       # first: one left rings on
           ("medEntries", "medication you added or changed", "medications you added or changed"),
           ("supply", "medication's supply settings", "medications' supply settings"),
           ("costPlans", "plan year", "plan years"), ("costBills", "bill", "bills"),
           ("familyEntries", "family history entry you added or hid", "family history entries you added or hid"),
           ("insurance", "insurance plan", "insurance plans"), ("followups", "follow-up", "follow-ups"),
           ("requests", "records request", "records requests"),
           ("appeals", "appeal of a claim or dispute of a bill", "appeals of claims and disputes of bills"),
           ("prep", "question or note for a visit", "questions and notes for visits"),
           ("docCatalog", "document's details", "documents' details"), ("docTags", "document tag", "document tags"),
           ("docLinks", "link between a document and a record", "links between documents and records"),
           ("docRules", "document rule", "document rules"))


def stays(summary):
    """What undoing an import leaves of what it brought (its job's summary), in words; None when nothing."""
    n = dict(summary.get("restored") or {})
    n["prep"] = n.get("prep", 0) + (summary.get("prepOwn") or {}).get("n", 0)
    said = [f"{n[k]:,} {one if n[k] == 1 else more}" for k, one, more in STAYING if n.get(k)]
    if not said:
        return None
    listed = ", ".join(said[:-1]) + " and " + said[-1] if len(said) > 1 else said[0]
    verb = "stays" if sum(n.get(k, 0) for k, _, _ in STAYING) == 1 and not (n.get("supply") or n.get("docCatalog")) else "stay"
    return f"Undo takes back this import's records and corrections. The {listed} it brought {verb}."
