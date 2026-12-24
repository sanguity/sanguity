"""What an import wrote for a profile (phone mode), so its Undo takes all of it back (history.undo): a Sanguity export's
corrections, journal, doses, schedule, medications, bills, plans and the rest, and what was chosen at a review.

One rule, read from the schema: every table with a profile's rows is noted and taken back, but for those in NOT_NOTED, each
with why. keep(), as an import is saved, compares the tables with how they were before it (before()) and notes, with the
import (imports.note, sealed, gone with it): each row it brought, by its id and print (rowprint), each it changed, as it was,
and each it took out. take_back(), as it's undone, deletes the first and puts back the others, each only while it's still as
the import left it: what the person has changed or decided again since is theirs, and stays, and is said (left).
- What an import found here already, and only matched, isn't its own: it goes with the import that brought it.
- Where a later import has replaced a row in turn, what was there before goes to that import's note, for its own undo, so any
  order ends the same. One the person removed and a later import brought again is the later one's.
- A match or choice made at a review stays while an import that made it or was read with it does: keep() notes those it was
  read with too, and the first's undo hands it to one.
- A row something of the person's hangs on stays (_settle), and an entry's photos stay with their entry.
- A row's files go with it, once that's committed, but never one another row names.
"""
import json, os, sqlite3

from . import bidi, crypto, db as dbm, labmap, records, rowprint

# the tables with a profile's rows whose rows aren't noted, each with why
NOT_NOTED = {
    "events": "the import's own go with it (records.drop), and those it changed go back by sync_changes",
    "series": "the import's own go with it (records.drop)",
    "results": "the import's own go with it (records.drop), and those it changed go back by sync_changes",
    "documents": "the import's own go with it (records.drop)",
    "document_text": "a document's text goes with the document",
    "sync_changes": "how undo puts back the records an import changed (sync.unapply)",
    "sync_removed": "how undo puts back the records a source's removal took out (sync.unapply)",
    "imports": "the app's own list of what came in: undo removes the import itself",
    "import_undos": "the app's own list of what was undone",
    "uploads": "the files an import was read from, which undo removes itself",
    "upload_files": "the files of an upload, gone with it",
    "jobs": "the app's own list of files read, kept without what was in them",
    "activity": "the app's own log of what was done, the undo too",
    "connections": "a connected source, which no file brings",
    "connect_pending": "a connection being made, which no file brings",
    "sync_skipped": "what a connected source couldn't send, which no file brings",
    "memberships": "who may open the profile, which no file says",
    "share_links": "a link the person made, which no file brings",
    "calendar_feeds": "a feed the person made, which no file brings",
    "outside_contacts": "the app's own list of the servers it asked",
    "latest_seen": "how far the person has looked, which no file says",
    "news_seen": "how far the person has looked, which no file says",
    "notify_optins": "what the person wants to be told, which no file says",
    "notify_sent": "the app's own list of what it told whom",
}
# a noted table's rows in words, one and more, those that act by themselves first: how what stays is said
WORDS = {
    "med_reminders": ("schedule line", "schedule lines"), "journal": ("journal entry", "journal entries"), "journal_photos": ("photo", "photos"),
    "journal_spots": ("place of a photo", "places of photos"), "med_doses": ("logged dose", "logged doses"),
    "med_entries": ("medication you added or changed", "medications you added or changed"),
    "med_supply": ("medication's supply settings", "medications' supply settings"), "cost_plans": ("plan year", "plan years"), "cost_bills": ("bill", "bills"),
    "cost_marks": ("mark on a payment", "marks on payments"), "family_entries": ("family history entry", "family history entries"),
    "insurance_plans": ("insurance plan", "insurance plans"), "followups": ("follow-up", "follow-ups"), "records_requests": ("records request", "records requests"),
    "claim_appeals": ("appeal of a claim or dispute of a bill", "appeals of claims and disputes of bills"),
    "visit_preps": ("appointment's visit prep", "appointments' visit preps"), "visit_prep_items": ("question or note for a visit", "questions and notes for visits"),
    "doc_catalog": ("document's details", "documents' details"), "doc_tags": ("document tag", "document tags"),
    "doc_links": ("link between a document and a record", "links between documents and records"), "doc_rules": ("document rule", "document rules"),
    "edits": ("correction", "corrections"), "same_results": ("decision about two results", "decisions about two results"),
    "look_marks": ("answer about a record", "answers about records"), "labmaps": ("lab name match", "lab name matches"),
    "labmap_changes": ("change of a lab's name", "changes of labs' names"), "csv_maps": ("spreadsheet's columns", "spreadsheets' columns"),
    "unit_choices": ("choice about a unit", "choices about units"), "settings": ("setting", "settings"),
}
AT_REVIEW = ("labmaps", "csv_maps", "unit_choices")   # the choices of a review: with an import_id, and used by later ones
# what may differ in a row that's still as it was: the app changes these by itself
LOOSE = ("id",                         # told by itself
         "used",                       # set when an import is read with it
         "import_id",                  # emptied when that import is undone
         "created_by", "changed_by",   # emptied when that account is removed
         "position")                   # moved when another of its list is
# ...and these parts of a row's sealed value: a rename moves what hangs on a medication (medications.follow), a record sent
# again what a correction found there, and a look at a visit's prep brings its appointment up to date (visitprep._refresh)
PARTS = {"edits": ("value", ("was", "holds", "other_holds")), "med_reminders": ("body", ("med",)), "med_doses": ("body", ("med",)), "med_entries": ("body", ("key",)),
         "med_supply": ("body", ("med",)), "journal": ("body", ("med",)), "visit_preps": ("body", ("appt",))}
BY_MED = {"med_reminders": "med", "med_doses": "med", "med_entries": "key", "med_supply": "med", "journal": "med"}   # what's kept by a medication's name, and where
LINKED = {"journal": "journal", "med_entries": "med", "cost_plans": "plan", "cost_bills": "bill", "followups": "followup",
          "records_requests": "request", "claim_appeals": "appeal"}   # what a document can be linked to besides a record (doccat)
BROKEN = (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError, crypto.KeyError_)   # what reading a row nobody checked can raise

UNREADABLE = ("What this import changed can't be read any more, so undoing it now could leave your records half changed. Nothing was "
              "changed. If you made a backup before this import, you can restore that instead.")


class Unreadable(Exception):
    """An import has a note, and it can't be read."""


# ---------------------------------------------------------------- the tables

def tables(db):
    """The tables whose rows are noted."""
    names = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall() if t not in NOT_NOTED]
    return [t for t in names if any(c[1] == "profile_id" for c in db.execute(f"PRAGMA table_info({t})"))]


def _one(db, table):
    """The columns a profile has one row of table for each value of; () when there are none."""
    if table == "settings":
        return ("key",)   # (its index is of expressions)
    for _, name, unique, origin, *_ in db.execute(f"PRAGMA index_list({table})").fetchall():
        if unique and origin != "pk":
            return tuple(c[2] for c in db.execute(f"PRAGMA index_info({name})") if c[2] != "profile_id")
    return ()


def _refs(db, table):
    """[(column, the table it names, what a deletion there does)]."""
    return [(r[3], r[2], r[6]) for r in db.execute(f"PRAGMA foreign_key_list({table})").fetchall()]


def rows(db, pid):
    """The rows as they are: {table: {id: row}}."""
    return {t: {r["id"]: dict(r) for r in db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (pid,))} for t in tables(db)}


def _print(table, opened):
    """What tells whether a row (rowprint.opened) is still as it was."""
    column, parts = PARTS.get(table, (None, ()))
    if column:
        try:
            value = json.loads(opened[column])
            opened = {**opened, column: {k: v for k, v in value.items() if k not in parts}}
        except BROKEN:   # (told by its text, then)
            pass
    return rowprint.of(opened, LOOSE)


def _of(table, row):
    return _print(table, rowprint.opened(table, dict(row)))


# ---------------------------------------------------------------- as an import is saved

def before(db, pid):
    """For keep(): how things are, as an import's transaction starts."""
    return rows(db, pid), {t: db.execute(f"SELECT IFNULL(MAX(id), 0) FROM {t}").fetchone()[0] for t in BY_MED}


def keep(db, pid, iid, was, used=None):
    """In import iid's own transaction, once all of it is saved: note what it changed since was (before()), and the choices
    made before it that it was read with (used: {table: ids})."""
    (was, tops), note, renamed = was, {"brought": {}, "made": {}, "used": {}, "replaced": [], "removed": []}, set()
    for t, now in rows(db, pid).items():
        had, one = was[t], _one(db, t)
        gone = {tuple(r[c] for c in one) if one else i: r for i, r in had.items() if i not in now}   # (one put in place of another has its own id)
        for i, r in now.items():
            if i in (used or {}).get(t, ()) and r["import_id"] != iid:
                note["used"].setdefault(t, {})[i] = _of(t, r)
            old = had.get(i) or (gone.pop(tuple(r[c] for c in one), None) if one else None)
            if old is None:
                new = rowprint.opened(t, r)
                note["made" if t in AT_REVIEW and r["import_id"] == iid else "brought"].setdefault(t, {})[i] = _print(t, new)
                if t == "edits" and r["action"] == "rename":
                    renamed.add(json.loads(new["value"])["title"])
            elif old != r and _of(t, old) != (left := _of(t, r)):
                note["replaced"].append([t, rowprint.opened(t, old), i, left])
        note["removed"] += [[t, rowprint.opened(t, r)] for r in gone.values()]
    if any(note.values()):
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({**note, **({"hung": _hung(db, pid, renamed, tops)} if renamed else {})}), iid))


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


# ---------------------------------------------------------------- its note

NONE = {"brought": {}, "made": {}, "used": {}, "replaced": [], "removed": [], "hung": None}


def _checked(note, known):
    """A note as keep() writes it, its ids numbers, or ValueError (or another of BROKEN): a backup restored may hold anything.
    What's of a table there isn't (known) is left out."""
    def need(ok):
        if not ok:
            raise ValueError("not a note")
    need(isinstance(note, dict))
    out = {**NONE}
    for k in ("brought", "made", "used"):
        need(all(isinstance(p, str) for x in note.get(k, {}).values() for p in x.values()))
        out[k] = {t: {int(i): p for i, p in x.items()} for t, x in note.get(k, {}).items() if t in known}
    for k, size in (("replaced", 4), ("removed", 2)):
        need(isinstance(note.get(k, []), list))
        need(all(isinstance(x, list) and len(x) == size and isinstance(x[0], str) and isinstance(x[1], dict) for x in note.get(k, [])))
        need(size == 2 or all(type(x[2]) is int and isinstance(x[3], str) for x in note.get(k, [])))
        out[k] = [x for x in note.get(k, []) if x[0] in known]
    if "hung" in note:
        need(all(isinstance(ids, list) and all(type(i) is int for i in ids) for ids in note["hung"].values()))
        out["hung"] = {t: ids for t, ids in note["hung"].items() if t in BY_MED}
    return out


def noted(db, iid):
    """What keep() noted with import iid (its ids as numbers); NONE's where it noted nothing. Raises Unreadable for a note
    that can't be read, which is another thing."""
    r = db.execute("SELECT note FROM imports WHERE id=? AND origin='upload'", (iid,)).fetchone()
    if not r or not r["note"]:
        return {**NONE}
    try:
        return _checked(records._dec(r["note"]), tables(db))
    except BROKEN:
        raise Unreadable() from None


def _others(db, pid, iid):
    """{id: its note} of the profile's other imports; one that can't be read has no say."""
    out = {}
    for (i,) in db.execute("SELECT id FROM imports WHERE profile_id=? AND id<>? AND note IS NOT NULL AND origin='upload' ORDER BY id", (pid, iid)).fetchall():
        try:
            out[i] = noted(db, i)
        except Unreadable:
            continue
    return out


# ---------------------------------------------------------------- as it's undone

def readable(ask):
    """ask()'s answer; None where the profile's records can't be put together. An undo is the way out of an import that made
    them so: it goes on without what it would have asked them."""
    try:
        return ask()
    except BROKEN:
        return None


class _Plan:
    """What undoing import iid does: gone ({table: {id: row}}, to delete), back ([(table, row, the id it takes the place of, or
    None)]), stays ({table: ids} of what it brought or changed and the person did since) and moved (the other imports' notes
    that change, {id: note})."""

    def __init__(self, db, pid, iid, note):
        self.db, self.pid, self.iid, self.note = db, pid, iid, note
        self.gone, self.back, self.stays, self.moved, self._now, self._ones = {}, [], {}, {}, {}, {}
        self._notes = None
        entries = [(t, row, i, left, False) for t, row, i, left in note["replaced"]]
        entries += [(t, None, i, p, k == "made") for k in ("brought", "made") for t, x in note[k].items() for i, p in x.items()]
        for entry in entries:
            self._entry(*entry)
        self.back += [(t, row, None) for t, row in note["removed"]]
        self._settle()

    @property
    def others(self):
        if self._notes is None:
            self._notes = _others(self.db, self.pid, self.iid)
        return self._notes

    def one(self, t):
        if t not in self._ones:
            self._ones[t] = _one(self.db, t)
        return self._ones[t]

    def _same(self, t, i, p, j, q):
        """Whether two notes are of one row: by its id, but where a profile has one row of a kind its print says it all."""
        return p == q and (i == j or bool(self.one(t)))

    def _row(self, t, i, left):
        """The row import iid left as (i, left), while it's still so, each told once; else None, and what's there instead is the
        person's unless a later import accounts for it."""
        r = self.db.execute(f"SELECT * FROM {t} WHERE id=? AND profile_id=?", (i, self.pid)).fetchone() if abs(i) < 2 ** 63 else None
        now = _of(t, r) if r is not None else None
        if now == left:
            return dict(r)
        if self.one(t):   # (one put back where its id was another's by then)
            if t not in self._now:
                self._now[t] = {_of(t, x): dict(x) for x in self.db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (self.pid,))}
            if left in self._now[t]:
                return self._now[t][left]
        if r is not None and not any(self._same(t, i, now, j, p) for other in self.others.values()
                                     for j, p in [*other["brought"].get(t, {}).items(), *other["made"].get(t, {}).items(),
                                                  *((x[2], x[3]) for x in other["replaced"] if x[0] == t)]):
            self.stays.setdefault(t, set()).add(i)
        return None

    def _give(self, k, t, row, i, left):
        """Note with import k, for its own undo, that it left (i, left) in place of row (None: of nothing)."""
        if row is None:
            self.others[k]["made" if t in AT_REVIEW else "brought"].setdefault(t, {})[i] = left
        else:
            self.others[k]["replaced"].append([t, row, i, left])
        self.moved[k] = self.others[k]

    def _entry(self, t, row, i, left, made):
        keyed = bool(self.one(t))
        if keyed and any(k > self.iid and left in other["brought"].get(t, {}).values() for k, other in self.others.items()):
            return   # removed since, and brought again by that one: its own
        if t in AT_REVIEW and left not in self.note["brought"].get(t, {}).values():   # a review's choice stays while an import that used it does
            if (k := next((k for k, other in self.others.items() if left in other["used"].get(t, {}).values()), None)) is not None:
                return self._give(k, t, row, i, left)
        # replaced by a later import: what was there before is that one's to put back. Asked first, as a yet later one may have
        # made the very same choice within the second; so only for a choice there's one of, or a row that's no longer as it was
        found = None if keyed else self._row(t, i, left)
        if found is None:
            held = next(((k, x) for k, other in self.others.items() if k > self.iid for x in other["replaced"]
                         if x[0] == t and self._same(t, x[1].get("id"), readable(lambda x=x: _print(t, x[1])), i, left)), None)
            if held:
                self.stays.get(t, set()).discard(i)
                self.others[held[0]]["replaced"].remove(held[1])
                return self._give(held[0], t, row, *held[1][2:])
            found = self._row(t, i, left) if keyed else None
        if found is not None and row is None:
            self.gone.setdefault(t, {})[found["id"]] = found
        elif found is not None:
            self.back.append((t, row, found["id"]))

    def _settle(self):
        """Keep what something that stays hangs on: a prep the person wrote a question in, a spot of their photo, a tag of their
        document. An entry's photos stay with it: they're part of it."""
        entries, refs = self.gone.get("journal", {}), {t: _refs(self.db, t) for t in tables(self.db)}
        photos = self.gone.get("journal_photos", {})
        part = {i: photos.pop(i) for i, r in list(photos.items()) if r["entry_id"] is not None and r["entry_id"] not in entries}
        places = {r["spot_id"] for r in part.values()}   # (part of it too: only the entry is said)
        for i in places & set(self.gone.get("journal_spots", {})):
            del self.gone["journal_spots"][i]
        kept = True
        while kept:
            kept = [(parent, i) for t, of in refs.items() for column, parent, _ in of if self.gone.get(parent)
                    for i in self._named(t, column) if i in self.gone[parent]]
            if self.gone.get("doc_tags"):
                kept += [("doc_tags", i) for t in ("doc_catalog", "doc_rules") for i in self._tags(t) if i in self.gone["doc_tags"]]
            for t, i in kept:
                self.gone[t].pop(i, None)
                self.stays.setdefault(t, set()).add(i)

    def _named(self, t, column):
        """What the rows of t that stay name in column."""
        return [r[1] for r in self.db.execute(f"SELECT id, {column} FROM {t} WHERE profile_id=? AND {column} IS NOT NULL", (self.pid,))
                if r[0] not in self.gone.get(t, {})]

    def _tags(self, t):
        """The tags that the rows of t that stay hold."""
        out = []
        for i, body in self.db.execute(f"SELECT id, body FROM {t} WHERE profile_id=?", (self.pid,)):
            if i not in self.gone.get(t, {}):
                out += [x for x in readable(lambda body=body: list(records._dec(body).get("tags") or ())) or () if isinstance(x, int)]
        return out

    def said(self):
        return _said({t: len(ids) for t, ids in self.stays.items() if ids})


def _said(n):
    said = [f"{n[t]:,} {one if n[t] == 1 else more}" for t, (one, more) in WORDS.items() if n.get(t)]
    return f"You changed or used part of what this import brought, and that stays: {_and(said)}." if said else None


def _and(items):
    return ", ".join(items[:-1]) + " and " + items[-1] if len(items) > 1 else items[0]


def left(db, pid, iid):
    """What undoing import iid would leave of what it brought, in words; None when nothing, or its note can't be read. The
    person's own Only me items are counted: right on a phone, with one person. A server mustn't take that over as it is, as
    every member of a profile sees its history."""
    try:
        plan = _Plan(db, pid, iid, noted(db, iid))
    except Unreadable:
        return None
    return " ".join(x for x in (plan.said(), _alone_then(db, pid, iid, plan)) if x) or None


def take_back(db, pid, iid, note):
    """In import iid's Undo, before anything else of it goes: what note (noted()'s) says it brought and changed. -> what stays,
    in words, or None."""
    plan = _Plan(db, pid, iid, note)
    files = [(t, r) for t in FILES for r in plan.gone.get(t, {}).values()]
    for t, rs in plan.gone.items():
        db.executemany(f"DELETE FROM {t} WHERE id=?", [(i,) for i in rs])
    for t, row, instead in plan.back:
        _put(db, pid, t, row, instead)
    for i, other in plan.moved.items():
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({k: v for k, v in other.items() if v is not None}), i))
    from . import doccat
    for t, kind in LINKED.items():   # a link to what's gone, as when it's deleted by hand
        for i, r in plan.gone.get(t, {}).items():
            if t != "med_entries" or readable(lambda r=r: records._dec(r["body"]).get("own")):
                doccat.drop_links(db, pid, ref={"type": kind, "id": i})
    if plan.gone or plan.back:
        labmap._settled(db, pid)   # the records as charted changed, and a review waiting plans its lab names again
    _drop_files(db, pid, files)
    return plan.said()


# the tables whose rows name files of the profile's folder, and in which columns
FILES = {"journal_photos": ("file",), "insurance_plans": ("front", "back")}


def _drop_files(db, pid, gone):
    """Remove the files of these rows ([(table, row)]) once this is committed, but for one another row names."""
    from . import insurance, journal_photos
    for t, r in gone:
        for name in (r[c] for c in FILES[t]):
            if name and os.path.basename(name) == name and not any(
                    db.execute(f"SELECT 1 FROM {t} WHERE profile_id=? AND {c}=?", (pid, name)).fetchone() for c in FILES[t]):
                dbm.after_commit(db, lambda t=t, name=name: (journal_photos if t == "journal_photos" else insurance)._unlink(pid, name))


def _put(db, pid, table, row, instead):
    """The profile's row again, in place of the one with id instead (None: of none), sealed anew, under its own id unless that's
    another's; the import and the accounts it names only while they're there. One the table won't take is left out, and
    instead stays."""
    sealed, columns = rowprint.sealed(table), [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
    db.execute("SAVEPOINT put_back")
    try:
        db.execute(f"DELETE FROM {table} WHERE id=?", (instead,))
        row = {k: crypto.enc(v) if k in sealed and isinstance(v, str) else v for k, v in row.items() if k in columns}
        row["profile_id"] = pid
        if db.execute(f"SELECT 1 FROM {table} WHERE id=?", (row.get("id"),)).fetchone():
            del row["id"]
        for column, of, gone in _refs(db, table):
            if gone == "SET NULL" and row.get(column) is not None and not db.execute(f"SELECT 1 FROM {of} WHERE id=?", (row[column],)).fetchone():
                row[column] = None
        db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", list(row.values()))
    except (sqlite3.IntegrityError, sqlite3.InterfaceError, sqlite3.ProgrammingError, OverflowError):
        db.execute("ROLLBACK TO put_back")
    db.execute("RELEASE put_back")


def alone(db, pid, had):
    """Once an import is undone: what's left of the schedule and the logged doses of a medication that isn't there any more and
    was before (had: medications.of_records' then), by name, in words; None when nothing."""
    from . import medications
    gone = {m["key"]: m["name"] for m in had}
    for m in readable(lambda: medications.of_records(db, pid)) or () if gone else ():
        gone.pop(m["key"], None)
    return _said_alone(db, pid, gone, {}, "isn't among your medications any more")


def _alone_then(db, pid, iid, plan):
    """alone()'s words of an import not undone yet: of the medications only it has, by its records or its own entries."""
    from . import medications
    own = [r for r in plan.gone.get("med_entries", {}).values() if readable(lambda r=r: records._dec(r["body"]).get("own"))]
    if not own and not any((readable(lambda b=b: records._dec(b).get("k")) in medications.MED_KINDS)
                           for (b,) in db.execute("SELECT body FROM events WHERE import_id=?", (iid,))):
        return None

    def only_its():
        data = json.loads(records.served(db, pid) or "{}")
        there = {medications.med_key(str(e.get("title"))) for e in data.get("events") or [] if e.get("k") in medications.MED_KINDS and e.get("imp") != iid and not e.get("hidden")}
        there |= {r["key"] for r in medications.listing(db, pid) if r["own"] and r["id"] not in plan.gone.get("med_entries", {})}
        return {m["key"]: m["name"] for m in [*(data.get("medications") or []), *(data.get("hiddenMeds") or [])] if m["key"] not in there}
    return _said_alone(db, pid, readable(only_its) or {}, plan.gone, "goes with this import")


def _said_alone(db, pid, gone, going, does):
    """What the schedule and the doses that stay (those not in going, {table: {id: row}}) say of the medications in gone ({key:
    name}), in words, or None. does: what becomes of one."""
    kinds = {}
    for t, what in (("med_reminders", "schedule"), ("med_doses", "logged doses")) if gone else ():
        for i, body in db.execute(f"SELECT id, body FROM {t} WHERE profile_id=?", (pid,)):
            if i not in going.get(t, {}) and (key := readable(lambda body=body: records._dec(body).get("med"))) in gone:
                kinds.setdefault(key, {})[what] = True
    out = []
    for key, what in kinds.items():
        name = " ".join("".join(c for c in bidi.strip(str(gone[key])) if c.isprintable() and c not in "“”\"").split())[:80]
        out.append(f"“{name}” {does}. Its {_and(list(what))} {'stays' if list(what) == ['schedule'] else 'stay'}.")
    return " ".join(out) or None
