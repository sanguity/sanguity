"""What an import wrote for a profile (phone mode), so its Undo takes all of it back (history.undo): a Sanguity export's
corrections, journal, doses, schedule, medications, bills, plans and the rest, and what was chosen at a review.

One rule, read from the schema: every table with a profile's rows is noted and taken back, but for those in NOT_NOTED, each
with why. keep(), as an import is saved, compares the tables with how they were before it (before()) and notes, with the
import (imports.note, sealed, gone with it): each row it brought, by its id and print (rowprint), each it changed, as it was,
and each it took out. take_back(), as it's undone, deletes the first and puts back the others, each only while it's still as
the import left it: what the person has changed or decided again since is theirs, and stays, and is said (left).
- What an import found here already, and only matched, isn't its own: it goes with the import that brought it.
- Where a later import has replaced a row in turn, what was there before goes to that import's note, for its own undo, so any
  order ends the same. What hangs on a medication (its schedule, its doses) goes with it through a rename, and back the way
  it came when the medication's name goes (settle). One the person removed and a later import brought again is the later one's.
- A match or choice made at a review stays while an import that made it or was read with it does: keep() notes those it was
  read with too, and the first's undo hands it to one.
- A row that can't be read any more goes too, as nobody can use it, or gives way to what it replaced; one with a plain sign that
  the person changed it, or that nothing plain could tell of, stays, and is said (_damaged).
- A row something of the person's hangs on stays (_settle), and an entry's photos stay with their entry.
- A row's files go with it, once that's committed, but never one another row names.
"""
import collections, json, os, sqlite3
from datetime import datetime, timedelta, timezone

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
PARTS = {"edits": ("value", ("was", "holds", "other_holds", "moved")), "med_reminders": ("body", ("med",)), "med_doses": ("body", ("med",)), "med_entries": ("body", ("key",)),
         "med_supply": ("body", ("med",)), "journal": ("body", ("med",)), "visit_preps": ("body", ("appt",))}
BY_MED = {"med_reminders": "med", "med_doses": "med", "med_entries": "key", "med_supply": "med", "journal": "med"}   # what's kept by a medication's name, and where
LINKED = {"journal": "journal", "med_entries": "med", "cost_plans": "plan", "cost_bills": "bill", "followups": "followup",
          "records_requests": "request", "claim_appeals": "appeal"}   # what a document can be linked to besides a record (doccat)
BROKEN = (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError, crypto.KeyError_)   # what reading a row nobody checked can raise

UNREADABLE = ("What this import changed can't be read any more, so undoing it now could leave your records half changed. Nothing was "
              "changed. If you made a backup before this import, you can restore that instead.")
UNREAD_SAID = "Some of what this import brought can't be read, so what undoing it would leave can't be said."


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
    return rows(db, pid)


def keep(db, pid, iid, was, used=None):
    """In import iid's own transaction, once all of it is saved: note what it changed since was (before()), and the choices
    made before it that it was read with (used: {table: ids})."""
    note, renamed = {"brought": {}, "made": {}, "used": {}, "replaced": [], "removed": [], "moved": {}}, set()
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
            elif old != r:
                if _of(t, old) != (left := _of(t, r)):
                    note["replaced"].append([t, rowprint.opened(t, old), i, left])
                if t in BY_MED and i in had and (way := [records._dec(x["body"]).get(BY_MED[t]) for x in (old, r)])[0] != way[1] and all(way):
                    note["moved"].setdefault(t, {})[i] = way
        note["removed"] += [[t, rowprint.opened(t, r)] for r in gone.values()]
    if any(note.values()):
        db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({**note, **({"hung": _hung(was, renamed)} if renamed else {})}), iid))


def _hung(was, titles):
    """{table: ids} of what was kept by one of these medications' names already, before the import (was) that gives the
    name to another."""
    from . import medications
    keys, out = {medications.med_key(x) for x in titles}, {}
    for t, field in BY_MED.items():
        for i, r in was[t].items():
            of = readable(lambda r=r: records._dec(r["body"]).get(field))   # (a damaged one hangs on none)
            if of and isinstance(of, str) and _key(t, of) in keys:
                out.setdefault(t, []).append(i)
    return out


def _key(t, of):
    """The key of the medication a row of t is kept by (BY_MED's field)."""
    from . import medications
    return medications.med_key(of) if t == "journal" else of


# ---------------------------------------------------------------- its note

NONE = {"brought": {}, "made": {}, "used": {}, "replaced": [], "removed": [], "moved": {}, "hung": None}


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
    need(all(isinstance(way, list) and len(way) == 2 and all(isinstance(x, str) for x in way) for x in note.get("moved", {}).values() for way in x.values()))
    out["moved"] = {t: {int(i): way for i, way in x.items()} for t, x in note.get("moved", {}).items() if t in BY_MED}
    if "hung" in note:
        need(all(isinstance(ids, list) and all(type(i) is int for i in ids) for ids in note["hung"].values()))
        out["hung"] = {t: ids for t, ids in note["hung"].items() if t in BY_MED}
    return out


def _note(db, iid, note):
    db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({k: v for k, v in note.items() if v is not None}), iid))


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
    for (i,) in db.execute("SELECT id FROM imports WHERE profile_id=? AND id IS NOT ? AND note IS NOT NULL AND origin='upload' ORDER BY id", (pid, iid)).fetchall():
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
    that change, {id: note}). Of what it left and can't be read any more ({table: ids}): lost goes, unread stays."""

    def __init__(self, db, pid, iid, note):
        self.db, self.pid, self.iid, self.note = db, pid, iid, note
        self.gone, self.back, self.stays, self.moved, self._now, self._ones = {}, [], {}, {}, {}, {}
        self._notes, self._seen, self.lost, self.unread = None, {}, {}, {}
        entries = [(t, row, i, left, False) for t, row, i, left in note["replaced"]]
        entries += [(t, None, i, p, k == "made") for k in ("brought", "made") for t, x in note[k].items() for i, p in x.items()]
        for entry in entries:
            self._entry(*entry)
        self.back += [(t, row, None) for t, row in note["removed"]]
        self._settle()
        self._links()
        for k, other in self.others.items() if note["moved"] else ():
            if _came_from(other["moved"], note["moved"]):
                self.moved[k] = other
        self._given()

    @property
    def others(self):
        if self._notes is None:
            self._notes = _others(self.db, self.pid, self.iid)
        return self._notes

    def one(self, t):
        if t not in self._ones:
            self._ones[t] = _one(self.db, t)
        return self._ones[t]

    def _given(self):
        """What was kept by a name this import gave, as a later one gave it too, wasn't that one's to leave there (hung): the
        name goes with the two of them."""
        titles = {readable(lambda r=r: records._dec(r["value"])["title"]) for r in self.gone.get("edits", {}).values() if r["action"] == "rename"} - {None}
        later = {k: other["hung"] for k, other in self.others.items() if k > self.iid and other["hung"]} if titles else {}
        if not later:
            return
        was = self.note["hung"] or {}
        theirs = _hung({t: {r["id"]: r for r in self.db.execute(f"SELECT id, body FROM {t} WHERE profile_id=?", (self.pid,)) if r["id"] not in was.get(t, ())}
                        for t in BY_MED}, titles)
        for k, hung in later.items():
            if any(set(ids) & set(theirs.get(t, ())) for t, ids in hung.items()):
                self.others[k]["hung"] = {t: [i for i in ids if i not in theirs.get(t, ())] for t, ids in hung.items()}
                self.moved[k] = self.others[k]

    def _held(self, k, part, t):
        """The prints of t's rows in a part of import k's note, gone through once."""
        if (k, part, t) not in self._seen:
            self._seen[k, part, t] = set((self.note if k == self.iid else self.others[k])[part].get(t, {}).values())
        return self._seen[k, part, t]

    def _replaced(self, k, t):
        """{print of the row it replaced: [entries]} of t's in import k's note, read once."""
        if (k, t) not in self._seen:
            out = self._seen[k, t] = {}
            for x in self.others[k]["replaced"]:
                if x[0] == t:
                    out.setdefault(readable(lambda x=x: _print(t, x[1])), []).append(x)
        return self._seen[k, t]

    def _row(self, t, i, left):
        """The row import iid left as (i, left), while it's still so, each told once; else None, and what's there instead is the
        person's unless a later import accounts for it."""
        r = self.db.execute(f"SELECT * FROM {t} WHERE id=? AND profile_id=?", (i, self.pid)).fetchone() if abs(i) < 2 ** 63 else None
        now = readable(lambda: _of(t, r)) if r is not None else None
        if now == left:
            return dict(r)
        if self.one(t):   # (one put back where its id was another's by then)
            if t not in self._now:
                self._now[t] = {readable(lambda x=x: _of(t, x)): dict(x) for x in self.db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (self.pid,))}
            if left in self._now[t]:
                return self._now[t][left]
        if r is not None and (now is None or _damaged(t, r)):
            return self._unusable(t, i, dict(r))
        if r is not None and not any(now in self._held(k, part, t) if self.one(t) else other[part].get(t, {}).get(i) == now
                                     for k, other in self.others.items() for part in ("brought", "made")) \
                and not any(x[0] == t and x[3] == now and (x[2] == i or self.one(t)) for other in self.others.values() for x in other["replaced"]):
            self.stays.setdefault(t, set()).add(i)
        return None

    def _unusable(self, t, i, r):
        """_row's answer for one that can't be read any more: a later import's is that one's to tell of; else it goes, if
        nothing says that the person changed it."""
        if any(k > self.iid and (any(i in other[part].get(t, {}) for part in ("brought", "made")) or any(x[0] == t and x[2] == i for x in other["replaced"]))
               for k, other in self.others.items()):
            return None
        goes = _untouched(t, r, self.iid, self.db.execute("SELECT at FROM imports WHERE id=?", (self.iid,)).fetchone()[0])
        (self.lost if goes else self.unread).setdefault(t, set()).add(i)
        return r if goes else None

    def _give(self, k, t, row, i, left):
        """Note with import k, for its own undo, that it left (i, left) in place of row (None: of nothing)."""
        if row is None:
            part = "made" if t in AT_REVIEW else "brought"
            self.others[k][part].setdefault(t, {})[i] = left
            self._held(k, part, t).add(left)
        else:
            self.others[k]["replaced"].append([t, row, i, left])
            self._seen.pop((k, t), None)
        self.moved[k] = self.others[k]

    def _entry(self, t, row, i, left, made):
        keyed = bool(self.one(t))
        if keyed and any(k > self.iid and left in self._held(k, "brought", t) for k in self.others):
            return   # removed since, and brought again by that one: its own
        if t in AT_REVIEW and left not in self._held(self.iid, "brought", t):   # a review's choice stays while an import that used it does
            if (k := next((k for k in self.others if left in self._held(k, "used", t)), None)) is not None:
                return self._give(k, t, row, i, left)
        # replaced by a later import: what was there before is that one's to put back. Asked first, as a yet later one may have
        # made the very same choice within the second; so only for a choice there's one of, or a row that's no longer as it was
        found = None if keyed else self._row(t, i, left)
        if found is None:
            held = next(((k, x) for k in self.others if k > self.iid for x in self._replaced(k, t).get(left, ()) if keyed or x[1].get("id") == i), None)
            if held:
                self.stays.get(t, set()).discard(i)
                self.others[held[0]]["replaced"].remove(held[1])
                self._replaced(held[0], t)[left].remove(held[1])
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

    def linked(self):
        """What goes that a document can be linked to: a link to it goes too, as when it's deleted by hand."""
        return [{"type": kind, "id": i} for t, kind in LINKED.items() for i, r in self.gone.get(t, {}).items()
                if t != "med_entries" or readable(lambda r=r: records._dec(r["body"]).get("own"))]

    def _links(self):
        """A link that goes so isn't said to stay."""
        from . import doccat
        links = [x["doc_links"] for x in (self.stays, self.unread) if x.get("doc_links")]
        to = {doccat.rec_hash(self.db, ref) for ref in self.linked()} if links else ()
        for ids in links:
            ids -= {i for i in ids if self.db.execute("SELECT rec_hash FROM doc_links WHERE id=?", (i,)).fetchone()[0] in to}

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

    def said(self, goes=False):
        """What stays, in words, or None; goes: and what goes with it as it can't be read."""
        hung = {t: ids & self.stays.get(t, set()) for t, ids in self.lost.items()}   # (_settle kept it)
        return " ".join(x for x in (
            _said({t: ids - hung.get(t, set()) for t, ids in self.stays.items()}, "You changed or used part of what this import brought, and that stays: {}."),
            _said({t: self.unread.get(t, set()) | hung.get(t, set()) for t in {*self.unread, *hung}}, UNREAD, "stays", "stay"),
            _said({t: ids - hung[t] for t, ids in self.lost.items()}, UNREAD, "goes with it", "go with it") if goes else None) if x) or None


UNREAD = "Of what this import brought or changed, {} can't be read, and {}."


def _said(ids, words, one="", more=""):
    """words with how many of what ({table: ids}) there are, and one or more as it's one or more; None for none."""
    n = {t: len(x) for t, x in ids.items()}
    said = [f"{n[t]:,} {WORDS[t][n[t] > 1]}" for t in WORDS if n.get(t)]
    return words.format(_and(said), one if sum(n.values()) == 1 else more) if said else None


def _damaged(t, r):
    """Whether something sealed in a row of t can't be read any more: it doesn't open, or isn't what's kept there."""
    from .phone_damage import opens
    for column in rowprint.sealed(t):
        if not opens(r[column]):
            return True
        if r[column] is not None and column in ("body", "value", "mapping", "sealed"):   # JSON
            value = readable(lambda: (json.loads(crypto.dec(r[column])),))
            if value is None or column == "body" and not isinstance(value[0], dict):
                return True
    return False


def _untouched(t, r, iid, at):
    """Whether the plain columns of a row of import iid (saved at at) tell that the person hasn't changed it since: an import
    writes no account, but for the person's own questions for a visit (made before it) and a review's choices (which name it).
    A place of a photo is renamed, and a tag, without a sign."""
    if t == "journal_spots" or not {"created_by", "changed_by"} & r.keys() or r.get("changed_by") is not None:
        return False
    return r.get("created_by") is None or t in AT_REVIEW and r["import_id"] == iid or (r.get("created") or at) < at


def _and(items):
    return ", ".join(items[:-1]) + " and " + items[-1] if len(items) > 1 else items[0]


def left(db, pid, iid):
    """What undoing import iid would leave of what it brought, in words; None when nothing, or its note can't be read. It closes
    no list and no review: where damage is in the way of saying it, that's what it says. The person's own Only me items are counted: right on a phone, with one person. A server mustn't take that over as it is, as
    every member of a profile sees its history."""
    try:
        plan = _Plan(db, pid, iid, noted(db, iid))
        return " ".join(x for x in (plan.said(goes=True), _alone_then(db, pid, iid, plan)) if x) or None
    except Unreadable:
        return None
    except Exception as e:   # weakened: only damage is said so, and all else is raised again
        from .phone_damage import of_damage
        if not of_damage(e):
            raise
        return UNREAD_SAID


def take_back(db, pid, iid, note):
    """In import iid's Undo, before anything else of it goes: what note (noted()'s) says it brought and changed. -> what stays,
    in words, or None."""
    plan = _Plan(db, pid, iid, note)
    files = [(t, r) for t in FILES for r in plan.gone.get(t, {}).values()]
    for t, rs in plan.gone.items():
        db.executemany(f"DELETE FROM {t} WHERE id=?", [(i,) for i in rs])
    for t, row, instead in plan.back:
        _put(db, pid, t, row, instead)
    for i, value in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action='rename'", (pid,)).fetchall() if note["moved"] else ():
        ways = _ways([value := readable(lambda value=value: records._dec(value))])   # the person's own renames of what this one named
        if ways and _came_from(ways, note["moved"]):
            value["moved"] = {k: [[i, *way] for i, way in ways[t].items()] for k, t in MOVED.items() if ways.get(t)}
            db.execute("UPDATE edits SET value=? WHERE id=?", (records._enc(value), i))
    for i, other in plan.moved.items():
        _note(db, i, other)
    from . import doccat
    for ref in plan.linked():
        doccat.drop_links(db, pid, ref=ref)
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


# ---------------------------------------------------------------- what hangs on a medication

MOVED = {"reminders": "med_reminders", "doses": "med_doses", "entries": "med_entries", "supply": "med_supply", "journal": "journal"}   # medications.follow's names


def _ways(values):
    """{table: {id: [from, to]}} of what these corrections (opened values) took along (edits.moved)."""
    out = {}
    for v in values:
        for k, items in (v.get("moved") or {}).items() if isinstance(v, dict) and isinstance(v.get("moved") or {}, dict) else ():
            for x in items if k in MOVED and isinstance(items, list) else ():
                if isinstance(x, list) and len(x) == 3 and type(x[0]) is int and all(isinstance(y, str) for y in x[1:]):
                    out.setdefault(MOVED[k], {})[x[0]] = x[1:]
    return out


def _came_from(ways, first):
    """What moved on in ways from where first took it, came from where that was before. -> whether any did"""
    found = [(way, first[t][i][0]) for t, x in ways.items() for i, way in x.items() if way[0] == first.get(t, {}).get(i, (None, None))[1]]
    for way, was in found:
        way[0] = was
    return bool(found)


def _homes(db, pid, note, had, there, now, to, hidden):
    """Where what hangs on a medication goes as an import is undone, {table: {id: (from, to, whether it's back)}}: back the way it came (by the
    import's note and the renames there still are), as far as a medication there is then (there: their keys; now: {record's id: its
    medication}; hidden: the keys of those there that aren't shown). What's been set on it since goes with the medication's newest
    record (to: {its key: medication}), also where the one left with its name is hidden. Where neither
    is there, it goes to the one whose records came in under one of those names. What a rename of the person's took along only
    as the import had made two medications one goes back to its own. had: the medications before the undo."""
    from . import medications
    names, came_as, ways = {m["key"] for m in had}, None, collections.defaultdict(list)   # ways: {(table, id): [(from, to, whose rename)]}
    for v in [None, *(v for (v,) in db.execute("SELECT value FROM edits WHERE profile_id=? AND action='rename'", (pid,)))]:
        v = v and readable(lambda v=v: records._dec(v))
        whose = readable(lambda v=v: medications.med_key(v["was"]["title"])) if v else None
        for t, x in (_ways([v]) if v else note["moved"]).items():
            for i, way in x.items():
                ways[t, i].append((*way, whose))
    hung, out = {t: set(ids) for t, ids in (note["hung"] or {}).items()}, {}
    for t, field in BY_MED.items():
        for i, body in db.execute(f"SELECT id, body FROM {t} WHERE profile_id=?", (pid,)):
            b = readable(lambda body=body: records._dec(body))
            at = b.get(field) if isinstance(b, dict) and not b.get("own") else None
            if not isinstance(at, str) or not at:
                continue
            first, hangs = note["moved"].get(t, {}).get(i), i in hung.get(t, ())
            own = next((o for was, to_, whose in ways.get((t, i), ()) if whose and to_ == at and (o := first[0] if first and was in first else was if hangs else None)
                        and whose != _key(t, o) in there), None)
            if own is not None:
                out.setdefault(t, {})[i] = (at, own, True)
                continue
            if not first and not hangs and _key(t, at) in hidden and (m := to.get(_key(t, at))) and m["key"] != _key(t, at):
                out.setdefault(t, {})[i] = (at, m["name"] if t == "journal" else m["key"], False)
                continue
            if _key(t, at) in there and not (first and first[1] == at and _key(t, first[0]) in there) or not first and _key(t, at) not in names:
                continue
            home, seen = at, []
            while home is not None and (home == at or _key(t, home) not in there):
                seen.append(home)
                home = next((was for was, to_, _ in ways.get((t, i), ()) if to_ == home and was not in seen), None)
            back = home is not None
            if home is None and not hangs and (m := to.get(_key(t, at))):
                home = m["name"] if t == "journal" else m["key"]
                if m["key"] not in there:
                    seen, home = [*seen, home], None
            if home is None:
                came_as = _came_as(db, now) if came_as is None else came_as
                if m := next((came_as[k] for x in reversed(seen) if (k := _key(t, x)) in came_as), None):
                    home = m["name"] if t == "journal" else m["key"]
            if home is not None:
                out.setdefault(t, {})[i] = (at, home, back)
    return out


def _came_as(db, now):
    """{key of the name a record came in under: the medication the newest of those is in now} (now: _homes')."""
    from . import medications
    out = {}
    for ch in records._chunks(list(now)):
        for i, body in db.execute(f"SELECT id, body FROM events WHERE id IN ({','.join('?' * len(ch))})", ch):
            b = records._dec(body)
            out.setdefault(medications.med_key(b.get("title")), []).append((str(b.get("t")), i))
    return {k: now[max(xs)[1]] for k, xs in out.items()}


def medicines(db, pid):
    """The profile's medications, the hidden among them."""
    from . import medications
    return medications.whole(db, pid)[0]


def named_since(db, pid, had):
    """{key of a medication in had (medicines'): the medication its newest record is in now}."""
    return _newest_in(had, _where(readable(lambda: medicines(db, pid)) or ()))


def _newest_in(had, where):
    from . import medications
    return {m["key"]: where[i] for m in had if (i := medications._newest(m)) in where}


def _where(meds):
    """{a record's id: the one of these medications it's of}."""
    return {i: m for m in meds for i in [i for sp in m.get("spans") or [] for i in sp.get("ids") or []] + [f["id"] for f in m.get("fills") or []]}


def settle(db, pid, note, had, mid):
    """Once an import is undone (note: noted()'s; had: the medications before, () where they couldn't be put
    together; mid: named_since's before its records went): what hangs on a medication that lost its name goes to the one it's in
    now (_homes). What's left of the schedule and the logged doses of one that isn't there any more is said by name, and what was
    set on two the import had made one, whose schedule lines are paused (_mixed); None when nothing."""
    from . import medications
    now = readable(lambda: medicines(db, pid))
    if now is None:
        medications.back(db, pid, {k: [[i, *way] for i, way in note["moved"].get(t, {}).items()] for k, t in MOVED.items()})
        return None
    there, where = {m["key"]: m for m in now}, _where(now)
    to = {k: there.get(m["key"], m) for k, m in {**mid, **_newest_in(had, where)}.items()}
    hidden = {m["key"] for m in now if m.get("hidden")}
    homes = _homes(db, pid, note, had, there, where, to, hidden)
    mixed = _mixed(db, pid, note, had, there, where, homes, hidden)
    _pause(db, pid, [i for x in mixed for i in x["pause"]])
    medications.back(db, pid, {k: [[i, home, at] for i, (at, home, _) in homes.get(t, {}).items()] for k, t in MOVED.items()})
    _hand_on(db, pid, homes)
    gone = {m["key"]: m["name"] for m in had if m["key"] not in there}
    return " ".join(x for x in (_said_alone(db, pid, gone, {}, "isn't among your medications any more"), _said_mixed(mixed, True)) if x) or None


def _mixed(db, pid, note, had, there, now, homes, hidden, going=None):
    """What was set on a medication since the import made it of two (or more), and goes to one of them (homes) as the name goes:
    [{"name", "of": [the names of those], "to": the one's, "lines": [each schedule line in words], "pause": [the ids of those that
    haven't ended], "n": {another table: how many}}]. going: what goes with the import ({table: ids}). Where the one left with the name is hidden,
    only what was set before anything was hidden: later, it was seen on the other alone."""
    of, out, last = {}, {}, _last_hidden(db, pid) if hidden else 0
    for m in had:
        if (m["key"] not in there or m["key"] in hidden) and len(names := {now[i]["key"]: now[i]["name"] for i in _where([m]) if i in now}) > 1:
            of[m["key"]] = (m["name"], names)
    ended = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()   # (over wherever the person is)
    for t, x in homes.items() if of else ():
        for i, (at, home, back) in x.items():
            if back or _key(t, at) not in of or i in note["moved"].get(t, {}) or i in (note["hung"] or {}).get(t, ()) or i in (going or {}).get(t, ()):
                continue
            if _key(t, at) in hidden and db.execute(f"SELECT created FROM {t} WHERE id=?", (i,)).fetchone()[0] >= last:
                continue
            name, names = of[_key(t, at)]
            into = out.setdefault((_key(t, at), _key(t, home)), {"name": name, "of": list(names.values()), "to": names.get(_key(t, home)) or home, "lines": [], "pause": [], "n": {}})
            if t != "med_reminders":
                into["n"][t] = into["n"].get(t, 0) + 1
                continue
            from . import phone_review
            b = records._dec(db.execute("SELECT body FROM med_reminders WHERE id=?", (i,)).fetchone()[0])
            into["lines"].append(readable(lambda b=b: phone_review._scheduled(b)) or "a schedule line")
            into["pause"] += [] if str(b.get("until") or "9") < ended else [i]
    return list(out.values())


def _last_hidden(db, pid):
    """When a medication was last hidden, as far as it's kept."""
    from . import medications
    at = db.execute("SELECT max(at) FROM edits WHERE profile_id=? AND action='hide'", (pid,)).fetchone()[0] or 0
    return max([at, *(r["changed"] or r["created"] or 0 for r, b in medications._rows(db, pid, medications._kept) if b.get("hidden"))])


def _pause(db, pid, ids):
    """Pause these schedule lines. One an import still here brought is still as that one left it."""
    for i in ids:
        old = _of("med_reminders", db.execute("SELECT * FROM med_reminders WHERE id=?", (i,)).fetchone())
        db.execute("UPDATE med_reminders SET paused=1 WHERE id=? AND profile_id=?", (i, pid))
        for k, other in _others(db, pid, None).items():
            if other["brought"].get("med_reminders", {}).get(i) == old:
                other["brought"]["med_reminders"][i] = _of("med_reminders", db.execute("SELECT * FROM med_reminders WHERE id=?", (i,)).fetchone())
                _note(db, k, other)
    if ids:
        records._bump(db, pid)


def _said_mixed(mixed, undone):
    """_mixed's in words, as it is once the import is undone or as it will be; None for nothing."""
    from . import phone_review as pr
    out = []
    for x in mixed:
        what = ([pr._first(x["lines"])] if x["lines"] else []) + [f"{n:,} {WORDS[t][n > 1]}" for t, n in x["n"].items()]
        out.append(f"{pr.quoted(x['name'])} {'was' if undone else 'is'} {_and([pr.quoted(n) for n in x['of']])} in one. What was set for it since this import "
                   f"{'is now' if undone else 'will then be'} under {pr.quoted(x['to'])}: {'; '.join(what)}. Check {'' if undone else 'then '}that it belongs there."
                   + (f" The schedule {'is' if undone else 'will be'} paused until you resume it." if x["pause"] else ""))
    return " ".join(out) or None


def _hand_on(db, pid, homes):
    """What went with its medication (_homes) to a name that an import still here gives came there by that import: noted with
    it, for its own undo."""
    from . import medications
    for k, other in (_others(db, pid, None) if homes else {}).items():
        given = {readable(lambda v=v: medications.med_key(records._dec(v)["title"])) for i in other["brought"].get("edits", {})
                 for (v,) in db.execute("SELECT value FROM edits WHERE id=? AND profile_id=? AND action='rename'", (i, pid))}
        new = {t: {i: [at, home] for i, (at, home, back) in x.items() if not back and _key(t, home) in given and i not in other["moved"].get(t, {})} for t, x in homes.items()}
        if any(new.values()):
            other["moved"] = {t: {**other["moved"].get(t, {}), **new.get(t, {})} for t in {*other["moved"], *new}}
            _note(db, k, other)


def still(db, pid, moved):
    """Of what a rename took along (edits.moved), as the person takes it back: what came from a medication there is. The rest,
    set under a name an import gave and that's gone since, goes with the medication (medications.follow)."""
    there = {m["key"] for m in medicines(db, pid)}
    return {k: [x for x in xs if _key(MOVED[k], x[1]) in there] for k, xs in (moved or {}).items()}


def _shown(db, pid):
    """(medications.whole's, the listing of the person's own medications); of the records that can be read, once for a connection, where they
    can't all be: what's damaged of one import says nothing about another."""
    from . import medications

    def ask(db):
        return records.made(db, pid, "medications to undo", None, lambda page, ids: medications.whole(db, pid)) or ((), (), {}), medications.listing(db, pid)
    try:
        return ask(db)
    except BROKEN:
        from . import phone_damage
        key = (pid, *db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone())
        if getattr(db, "rest", (None,))[0] != key:
            with phone_damage.readable(db, pid) as (rest, _):
                db.rest = key, ask(rest)
        return db.rest[1]


def _alone_then(db, pid, iid, plan):
    """settle()'s words of an import not undone yet: of the medications whose name goes with it."""
    from . import medications
    own = [r for r in plan.gone.get("med_entries", {}).values() if readable(lambda r=r: records._dec(r["body"]).get("own"))]
    if not own and plan.note["hung"] is None and not any((readable(lambda b=b: records._dec(b).get("k")) in medications.MED_KINDS)
                           for (b,) in db.execute("SELECT body FROM events WHERE import_id=?", (iid,))):
        return None

    def then():
        (had, fixes, hides), listed = _shown(db, pid)
        named, where = {i for x in fixes if x["action"] == "rename" and x["id"] in plan.gone.get("edits", {}) for i in x["ids"]}, _where(had)
        name, now = {}, {}
        for ch in records._chunks(list(where)):
            for i, of, body in db.execute(f"SELECT id, import_id, body FROM events WHERE id IN ({','.join('?' * len(ch))})", ch):
                title = str(records._dec(body).get("title"))   # without the name it gives
                name[i] = {"key": medications.med_key(title), "name": title} if i in named else {k: where[i][k] for k in ("key", "name")}
                if of != iid:
                    now[i] = name[i]
        there = {m["key"] for m in now.values()} | {r["key"] for r in listed if r["own"] and r["id"] not in plan.gone.get("med_entries", {})}
        shown = {m["key"] for i, m in now.items() if i not in hides or hides[i] in plan.gone.get("edits", {})}
        entry = {r["key"] for r in listed if r.get("hidden") and r["id"] not in plan.gone.get("med_entries", {})}
        hidden = {m["key"] for m in now.values() if m["key"] not in shown or m["key"] in entry}
        homes = _homes(db, pid, plan.note, had, there, now, _newest_in(had, name), hidden)
        return {m["key"]: m["name"] for m in had if m["key"] not in there}, homes, _said_mixed(_mixed(db, pid, plan.note, had, there, now, homes, hidden, plan.gone), False)
    gone, homes, mixed = readable(then) or ({}, {}, None)
    return " ".join(x for x in (_said_alone(db, pid, gone, {t: {*plan.gone.get(t, {}), *homes.get(t, {})} for t in BY_MED}, "goes with this import"), mixed) if x) or None


def _said_alone(db, pid, gone, going, does):
    """What the schedule and the doses that stay (those not in going, {table: ids}) say of the medications in gone ({key:
    name}), in words, or None. does: what becomes of one."""
    kinds = {}
    for t, what in (("med_reminders", "schedule"), ("med_doses", "logged doses")) if gone else ():
        for i, body in db.execute(f"SELECT id, body FROM {t} WHERE profile_id=?", (pid,)):
            key = readable(lambda body=body: records._dec(body).get("med")) if i not in going.get(t, {}) else None
            if isinstance(key, str) and key in gone:
                kinds.setdefault(key, {})[what] = True
    out = []
    for key, what in kinds.items():
        name = " ".join("".join(c for c in bidi.strip(str(gone[key])) if c.isprintable() and c not in "“”\"").split())[:80]
        out.append(f"“{name}” {does}. Its {_and(list(what))} {'stays' if list(what) == ['schedule'] else 'stay'}.")
    return " ".join(out) or None
