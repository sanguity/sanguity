"""The corrections an uploaded Sanguity export's import brought (export.restore: the edits, same-result decisions, Costs
marks, Waiting for you's answers, lab name matches and re-files, spreadsheet columns and unit choices) and its changes to
medications and their supply settings, so its Undo takes them back (history.undo), those on records that were in the
profile before it too. A medication of the person's own it brought stays, as the rest it put back does, its supply
settings with it.

keep(), as the import is saved (jobs._save), notes each row it added to TABLES with the import (imports.note, sealed, gone
with it): the row's id and a print of what it says (rowprint). take_back(), in the Undo's transaction, deletes each that's
still as the import left it. One the person changed, or decided again, since is theirs and stays, as everything of the
profile's own does: an import never changes or replaces those. What the app changes by itself (a record's key moved by a
rebuild of the setup build, a match an import was read with since) doesn't make a row the person's.

What an import found in the profile already isn't noted: it goes with the import that brought it, as a record both files
had does. An import saved before this was kept, one of server.manage and any other than an export's have no such note, and
their undo leaves the corrections as they are.
"""
import json, logging

from . import crypto, edits, rowprint

log = logging.getLogger("sanguity.brought")

# the tables, each with what the app changes by itself in a row: its columns, and the parts of its sealed value or body
TABLES = {"edits": (("target", "target_key", "other", "other_key"), ("was", "holds", "other_holds")),   # (edits.follow_rebuild, follow_result)
          "same_results": ((), ()),
          "cost_marks": (("target", "target_key"), ()),   # (records.rekey_stamped)
          "look_marks": (("target",), ("key", "other")),   # (lookmarks.move_keys)
          "labmaps": (("used",), ()),
          "labmap_changes": (("series",), ("series",)),   # (labmap.follow_rebuild: the names it charts them under stay)
          "csv_maps": (("used",), ()),
          "unit_choices": (("used",), ()),
          "med_entries": ((), ("key",)), "med_supply": ((), ("med",))}   # (medications.follow: a rename takes them with it)
MEDS = ("med_entries", "med_supply")   # said apart from the corrections
# what's kept by a medication's name, and where in its body
BY_MED = {"med_reminders": "med", "med_doses": "med", "med_entries": "key", "med_supply": "med", "journal": "med"}


def _print(table, row):
    """rowprint.of a row of table, but for what the app changes by itself."""
    columns, parts = TABLES[table]
    row = rowprint.opened(table, dict(row))
    if parts:
        sealed = "body" if table in MEDS else "value"
        value = json.loads(row[sealed]) if row[sealed] is not None else {}
        kept = {k: v for k, v in value.items() if k not in parts}
        if table == "labmap_changes":
            kept["names"] = sorted(set((value.get("series") or {}).values()))
        row[sealed] = kept
    return rowprint.of(row, ("id", *columns))


def _as_left(table, row, said):
    """Whether a row still says what it was noted with (said, its _print); one that can't be read doesn't, and stays."""
    try:
        return _print(table, row) == said
    except (ValueError, TypeError, AttributeError):   # (or it holds another kind of value)
        return False


def before(db, pid):
    """For added() and keep(): the rows there are, as an import's transaction starts."""
    return ({t: {i for (i,) in db.execute(f"SELECT id FROM {t} WHERE profile_id=?", (pid,))} for t in TABLES},
            {t: db.execute(f"SELECT IFNULL(MAX(id), 0) FROM {t}").fetchone()[0] for t in BY_MED})


def added(db, pid, was):
    """The rows added since was (before()): {table: [row]}, only the tables with any; no medication of the person's own,
    nor its supply settings."""
    out = {}
    for t, had in was[0].items():
        new = [i for (i,) in db.execute(f"SELECT id FROM {t} WHERE profile_id=? ORDER BY id", (pid,)) if i not in had]
        if new:
            out[t] = [db.execute(f"SELECT * FROM {t} WHERE id=?", (i,)).fetchone() for i in new]
    body, own = lambda r: json.loads(crypto.dec(r["body"])), {None}   # noqa: E731
    for t, of in (("med_entries", lambda b: b.get("key") if b.get("own") else None), ("med_supply", lambda b: b.get("med") if b.get("med") in own else None)):
        mine = {r["id"]: of(body(r)) for r in out.get(t, ())}
        own |= set(mine.values())
        if t in out and not (left := [r for r in out[t] if mine[r["id"]] is None]):
            del out[t]
        elif t in out:
            out[t] = left
    return out


def keep(db, pid, iid, was, data):
    """In import iid's own transaction, once the corrections of its export (data) are in: note the rows added since was
    (before()). -> (how many corrections they are, how many changes to medications), as said() counts them."""
    rows = added(db, pid, was)
    if not rows:
        return 0, 0
    note = {"brought": {t: {str(r["id"]): _print(t, r) for r in new} for t, new in rows.items()}}
    if (counts := _counts(db, pid, rows, data)):
        note["counts"] = counts
    named = [json.loads(crypto.dec(r["value"]))["title"] for r in rows.get("edits", ()) if r["action"] == "rename"]
    if named:
        note["hung"] = _hung(db, pid, named, was[1])
    db.execute("UPDATE imports SET note=? WHERE id=?", (crypto.enc(json.dumps(note, separators=(",", ":"))), iid))
    return said({t: [r["id"] for r in new] for t, new in rows.items()}, counts)


def _counts(db, pid, rows, data):
    """{table: {id: how many corrections it is}} of the rows that aren't one, counted as the review does (export.brings):
    none for an entry moved with its rule, one for each lab a change re-filed."""
    out = {}
    fix = data.get("corrections") if isinstance(data.get("corrections"), dict) else {}
    kinds = {edits.target_hash(crypto.mended(x["key"])) for x in fix.get("edits") or () if x.get("action") == "kind"}
    for r in rows.get("edits", ()):
        if r["action"] == "kind" and r["target"] not in kinds:
            out.setdefault("edits", {})[str(r["id"])] = 0
    if rows.get("labmap_changes"):
        from . import labmap
        series, seen = {str(sid): labmap.ident(b) for sid, _, _, b in labmap._series(db, pid)}, set()
        for r in rows["labmap_changes"]:
            labs = {series.get(i) for i in json.loads(crypto.dec(r["value"]))["series"]} - seen
            seen |= labs
            out.setdefault("labmap_changes", {})[str(r["id"])] = len(labs)
    return out


def said(ids, counts):
    """(how many corrections the rows ids ({table: [id]}) are, how many changes to medications): the one count of them the
    saved card, Import history, the Undo's question and the activity log say. counts: _counts'."""
    n = {t: sum(counts.get(t, {}).get(str(i), 1) for i in x) for t, x in ids.items()}
    return sum(k for t, k in n.items() if t not in MEDS), sum(n.get(t, 0) for t in MEDS)


def _hung(db, pid, titles, tops):
    """{table: ids} of what was kept by one of these medications' names already, before the import (tops) that gave the
    name to another."""
    from . import medications
    keys, out = {medications.med_key(x) for x in titles}, {}
    for t, field in BY_MED.items():
        for i, body in db.execute(f"SELECT id, body FROM {t} WHERE profile_id=? AND id<=?", (pid, tops[t])):
            of = json.loads(crypto.dec(body)).get(field)
            if of and (medications.med_key(of) if t == "journal" else of) in keys:
                out.setdefault(t, []).append(i)
    return out


def noted(db, iid):
    """What keep() noted with import iid: ({table: {id: print}}, hung, counts (_counts')). hung: None unless it renamed a record; else what
    was kept by the new names before it, {table: ids}, which stays there when the names go (medications.follow's leave)."""
    r = db.execute("SELECT note FROM imports WHERE id=? AND origin='upload'", (iid,)).fetchone()
    try:
        note = json.loads(crypto.dec(r["note"])) if r and r["note"] else {}
        rows = {t: {int(i): p for i, p in x.items()} for t, x in (note.get("brought") or {}).items() if t in TABLES}
        hung, counts = note.get("hung"), note.get("counts") or {}
        if not (hung is None or isinstance(hung, dict)):   # (without it, what hung on a renamed medication can't be told apart)
            raise ValueError
    except (ValueError, TypeError, AttributeError):   # (one that can't be read notes nothing: the corrections stay)
        log.warning("import %s: what was noted of its corrections can't be read, so they stay after its undo", iid)
        return {}, None, {}
    if not isinstance(counts, dict) or not all(isinstance(x, dict) and all(isinstance(n, int) for n in x.values()) for x in counts.values()):
        log.warning("import %s: how its corrections were counted can't be read; each counts as one", iid)
        counts = {}
    return rows, hung, counts


def take_back(db, pid, iid, rows, counts):
    """In import iid's Undo: delete the rows (noted()'s) that are still as it left them. One a later import still here
    noted too is that one's: removed by the person since and brought again, under an id given again (a Costs mark's).
    -> how many went (said()'s; counts: noted()'s)."""
    if not rows:
        return 0, 0
    later = [noted(db, i)[0] for (i,) in db.execute("SELECT id FROM imports WHERE profile_id=? AND id>? AND origin='upload' AND note IS NOT NULL",
                                                    (pid, iid)).fetchall()]
    gone = {}
    for t, prints in rows.items():
        for i, p in prints.items():
            r = db.execute(f"SELECT * FROM {t} WHERE id=? AND profile_id=?", (i, pid)).fetchone()
            if r is not None and _as_left(t, r, p) and not any(x.get(t, {}).get(i) == p for x in later):
                db.execute(f"DELETE FROM {t} WHERE id=?", (i,))
                gone.setdefault(t, []).append(i)
    if gone:
        from . import labmap
        labmap._settled(db, pid)   # the records as charted changed, and a review waiting plans its lab names again
    return said(gone, counts)
