"""The corrections an uploaded Sanguity export's import brought (export.restore: the edits, same-result decisions, Costs
marks, Waiting for you's answers, lab name matches and re-files, spreadsheet columns and unit choices), so its Undo takes
them back (history.undo), those on records that were in the profile before it too.

keep(), as the import is saved (jobs._save), notes each row it added to TABLES with the import (imports.note, sealed, gone
with it): the row's id and a print of what it says (rowprint). take_back(), in the Undo's transaction, deletes each that's
still as the import left it. One the person changed, or decided again, since is theirs and stays, as everything of the
profile's own does: an import never changes or replaces those. What the app changes by itself (a record's key moved by a
rebuild of the setup build, a match an import was read with since) doesn't make a row the person's.

What an import found in the profile already isn't noted: it goes with the import that brought it, as a record both files
had does. An import saved before this was kept, one of server.manage and any other than an export's have no such note, and
their undo leaves the corrections as they are.
"""
import json

from . import crypto, edits, rowprint

# the tables, each with what the app changes by itself in a row: its columns, and the parts of its sealed value
TABLES = {"edits": (("target", "target_key", "other", "other_key"), ("was", "holds", "other_holds")),   # (edits.follow_rebuild, follow_result)
          "same_results": ((), ()),
          "cost_marks": (("target", "target_key"), ()),   # (records.rekey_stamped)
          "look_marks": (("target",), ("key", "other")),   # (lookmarks.move_keys)
          "labmaps": (("used",), ()),
          "labmap_changes": (("series",), ("series",)),   # (labmap.follow_rebuild: the names it charts them under stay)
          "csv_maps": (("used",), ()),
          "unit_choices": (("used",), ())}
# what's kept by a medication's name, and where in its body
BY_MED = {"med_reminders": "med", "med_doses": "med", "med_entries": "key", "med_supply": "med", "journal": "med"}


def _print(table, row):
    """rowprint.of a row of table, but for what the app changes by itself."""
    columns, parts = TABLES[table]
    row = rowprint.opened(table, dict(row))
    if parts:
        value = json.loads(row["value"]) if row["value"] is not None else {}
        kept = {k: v for k, v in value.items() if k not in parts}
        if table == "labmap_changes":
            kept["names"] = sorted(set((value.get("series") or {}).values()))
        row["value"] = kept
    return rowprint.of(row, ("id", *columns))


def before(db, pid):
    """For added() and keep(): the rows there are, as an import's transaction starts."""
    return ({t: {i for (i,) in db.execute(f"SELECT id FROM {t} WHERE profile_id=?", (pid,))} for t in TABLES},
            {t: db.execute(f"SELECT IFNULL(MAX(id), 0) FROM {t}").fetchone()[0] for t in BY_MED})


def added(db, pid, was):
    """The rows added since was (before()): {table: [row]}, only the tables with any."""
    out = {}
    for t, had in was[0].items():
        new = [i for (i,) in db.execute(f"SELECT id FROM {t} WHERE profile_id=? ORDER BY id", (pid,)) if i not in had]
        if new:
            out[t] = [db.execute(f"SELECT * FROM {t} WHERE id=?", (i,)).fetchone() for i in new]
    return out


def keep(db, pid, iid, was):
    """In import iid's own transaction, once its export's corrections are in: note the rows added since was (before())."""
    rows = added(db, pid, was)
    if not rows:
        return
    note = {"brought": {t: {str(r["id"]): _print(t, r) for r in new} for t, new in rows.items()}}
    named = [json.loads(crypto.dec(r["value"]))["title"] for r in rows.get("edits", ()) if r["action"] == "rename"]
    if named:
        note["hung"] = _hung(db, pid, named, was[1])
    db.execute("UPDATE imports SET note=? WHERE id=?", (crypto.enc(json.dumps(note, separators=(",", ":"))), iid))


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
    """What keep() noted with import iid: ({table: {id: print}}, hung). hung: None unless it renamed a record; else what
    was kept by the new names before it, {table: ids}, which stays there when the names go (medications.follow's leave)."""
    r = db.execute("SELECT note FROM imports WHERE id=? AND origin='upload'", (iid,)).fetchone()
    note = json.loads(crypto.dec(r["note"])) if r and r["note"] else {}
    rows = {t: {int(i): p for i, p in x.items()} for t, x in (note.get("brought") or {}).items() if t in TABLES}
    return rows, note.get("hung")


def take_back(db, pid, iid, rows):
    """In import iid's Undo: delete the rows (noted()'s) that are still as it left them. One a later import still here
    noted too is that one's: removed by the person since and brought again, under an id given again (a Costs mark's).
    -> how many went, a category rule with the entries it moved as one (as export.restore counts them)."""
    if not rows:
        return 0
    later = [noted(db, i)[0] for (i,) in db.execute("SELECT id FROM imports WHERE profile_id=? AND id>? AND origin='upload' AND note IS NOT NULL",
                                                    (pid, iid)).fetchall()]
    gone, rules, moved = [], set(), []
    for t, prints in rows.items():
        for i, p in prints.items():
            r = db.execute(f"SELECT * FROM {t} WHERE id=? AND profile_id=?", (i, pid)).fetchone()
            if r is not None and _print(t, r) == p and not any(x.get(t, {}).get(i) == p for x in later):
                db.execute(f"DELETE FROM {t} WHERE id=?", (i,))
                gone.append(t)
                if t == "edits" and r["action"] in ("kind", edits.RULE):
                    batch = json.loads(crypto.dec(r["value"])).get("batch")
                    rules.add(batch) if r["action"] == edits.RULE else moved.append(batch)
    if gone:
        from . import labmap
        labmap._settled(db, pid)   # the records as charted changed, and a review waiting plans its lab names again
    return len(gone) - sum(b is not None and b in rules for b in moved)
