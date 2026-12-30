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
  it came when the medication's name goes (settle): to the medication it was set on, which the notes say by its records
  (_set_on), as a name can be another's by then. Whether a schedule may remind there, and what's said, is phone_lines.py's. One the
  person removed and a later import brought again is the later one's.
- A match or choice made at a review stays while an import that made it or was read with it does: keep() notes those it was
  read with too, and the first's undo hands it to one.
- A row that can't be read any more goes too, as nobody can use it, or gives way to what it replaced; one with a plain sign that
  the person changed it, or that nothing plain could tell of, stays, and is said (_damaged).
- A row something of the person's hangs on stays (_settle), and an entry's photos stay with their entry.
- A row's files go with it, once that's committed, but never one another row names.
"""
import collections, json, os, sqlite3
from datetime import datetime, timedelta, timezone

from . import crypto, db as dbm, labmap, phone_lines, records, rowprint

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
    "med_reminders": ("schedule", "schedules"), "journal": ("journal entry", "journal entries"), "journal_photos": ("photo", "photos"),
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
              "changed. If you made a backup before this import, you can bring that back instead.")
CANT_SAID = ("What this import changed can't be read any more, so it can't be undone. If you made a backup before this import, you can bring "
             "that back instead.")   # (beforehand)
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


def _all(db, pid, table):
    """(the query of the profile's rows of table, its values). Among its settings are the units the person looks at, which an
    export can bring to a profile and which are the person's own (phone_move.py)."""
    if table != "settings":
        return f"SELECT * FROM {table} WHERE profile_id=?", (pid,)
    from . import phone
    return "SELECT * FROM settings WHERE (profile_id=? OR profile_id IS NULL AND user_id=? AND key='units')", (pid, phone.person_id(db))


def rows(db, pid):
    """The rows as they are: {table: {id: row}}."""
    return {t: {r["id"]: dict(r) for r in db.execute(*_all(db, pid, t))} for t in tables(db)}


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
    return rows(db, pid), hanging(db, pid, note=False)


def keep(db, pid, iid, marks, used=None):
    """In import iid's own transaction, once all of it is saved: what's set on a medication is paused where the import leaves it in doubt (phone_lines.told);
    then note what the import changed since marks (before()), and the choices made before it that it was read with (used: {table: ids})."""
    was, then = marks
    stopped = phone_lines.told(db, pid, then, "import")[1]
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
    others, of = _others(db, pid, iid), {}
    said = {(t, i) for n in others.values() for t, x in (n["of"] or {}).items() for i in x}
    for (t, i), m in then.sets.items():   # (what each was set on, as no earlier import's note says)
        if (t, i) not in said:
            of.setdefault(t, {})[i] = m
    _all_say(db, others)
    now = readable(lambda: _where(medicines(db, pid))) if then.where else None
    if now:
        _left_with(db, pid, then, now, others, of)
    named = {i: m["key"] for i, m in then.where.items() if i in now and now[i]["key"] != m["key"]} if now else {}
    _note(db, iid, {**note, "hung": _hung(was, renamed) if renamed else None, "of": of, "stopped": stopped, "named": named})


def _left_with(db, pid, then, now, notes, of):
    """An import has given a record another name in place, and it's another medication's by that: it isn't of what was set on it any more where that has
    stayed with one it was set on too (then: hanging()'s before it; now: _where's; notes, of: the earlier imports' and this one's)."""
    came, at = _came_as(db, now, more=_ids(then.sets))[1], lambda x: x in now and now[x]["key"]
    went = {i for i, k in then.came.items() if came.get(i, k) != k}
    rows = _hanging(_rows_kept(db, pid)) if went else {}
    for (t, i), its in then.sets.items() if went else ():
        key = then.rows.get((t, i), {}).get("key")
        left = [*its[:2], *(x for x in its[2:] if x not in went or at(x) == key)]
        if left != its and rows.get((t, i), {}).get("key") == key and any(at(x) == key for x in its[2:]):
            for k, n in notes.items():
                if i in (n["of"] or {}).get(t, {}):
                    n["of"][t][i] = left
                    _note(db, k, n)
            if i in of.get(t, {}):
                of[t][i] = left


def _all_say(db, notes):
    """The notes ({id: note}) from before they said what a row was set on do now, as a later one has it (_known)."""
    for k, n in notes.items():
        if n["of"] is None:
            n["of"] = {}
            _note(db, k, n)


def _still_unsaid(notes, known, kept, meds, hides, lost):
    """What no note's "of" says (notes: {id: note}) of the rows kept, as _set_on has it: by known (_known), else by meds. Where a
    note is from before they did, a record could have been hidden since: it's of all of them then."""
    hides = {} if any(n["of"] is None for n in notes.values()) else hides
    said = {(t, i) for n in notes.values() for t, x in (n["of"] or {}).items() for i in x}
    new = {t: {i: r for i, r in kept[t].items() if (t, i) not in said} for t in BY_MED}
    out = _set_on({t: {i: r for i, r in x.items() if (t, i) not in known} for t, x in new.items()}, meds, hides, lost=lost)
    for t, x in new.items():
        if old := {i: known[t, i] for i in x if (t, i) in known}:
            out[t] = {**out.get(t, {}), **old}
    return out


def _before_import(db, pid, notes, k, given=None):
    """(the medications as they'd be without import k and those after it (notes: {id: note}), what's hidden then: whole()'s, and its lost)."""
    from . import medications
    lost = set()
    meds, _, hides = medications.whole(db, pid, but={i for j, n in notes.items() if j >= k for i in n["brought"].get("edits", {})}, given=given, lost=lost)
    ids = [i for m in meds for i in medications.ids_of(m)]
    late = {i for ch in records._chunks(ids) for (i,) in db.execute(f"SELECT id FROM events WHERE import_id>=? AND id IN ({','.join('?' * len(ch))})", (k, *ch))}
    return [{**m, "without": late} for m in meds], hides, lost


def _known(db, pid, notes, given=None):
    """{(table, id): what it was set on (_set_on)} as the notes ({id: note}) say. One from before they did says of what was here before
    it which name that was kept by: it's that medication's, as they were without that import and the later ones. What one of those took
    a record away from can have been set before or after that: it's of all of them. notes has every import whose corrections are in by
    now, the one being kept too."""
    out = {(t, i): m for _, n in sorted(notes.items(), reverse=True) for t, x in (n["of"] or {}).items() for i, m in x.items()}
    old = sorted(k for k, n in notes.items() if n["of"] is None and (n["moved"] or n["hung"] is not None))
    for k in old:
        first, bodies = {}, {}
        for t in BY_MED:
            for i in {*notes[k]["moved"].get(t, {}), *(notes[k]["hung"] or {}).get(t, ())}:
                if (t, i) in out or not (r := db.execute(f"SELECT id, body FROM {t} WHERE id=? AND profile_id=?", (i, pid)).fetchone() if abs(i) < 2 ** 63 else None):
                    continue
                bodies.setdefault(t, {})[i] = r
                if ways := [notes[j]["moved"][t][i] for j in sorted(notes) if j >= k and i in notes[j]["moved"].get(t, {})]:
                    first[t, i] = ways[0][0]
        if bodies and (got := readable(lambda k=k: _before_import(db, pid, notes, k, given))):
            out.update({(t, i): of for t, x in _set_on(bodies, got[0], {}, first, got[2]).items() for i, of in x.items()})
    states = [readable(lambda k=k: _before_import(db, pid, notes, k, given)) for k in ([*old, old[-1] + 1] if old else ())]
    if states and all(states):
        rest = {t: {i: r for i, r in x.items() if (t, i) not in out} for t, x in _rows_kept(db, pid).items()}
        since = {(t, i): way[0] for j in sorted(notes, reverse=True) if j > old[-1] for t, x in notes[j]["moved"].items() for i, way in x.items()}
        *then, last = [_set_on(rest, meds, {}, since, lost) for meds, _, lost in states]
        for t, x in last.items():
            for i, of in x.items():
                if of and (more := [y for s in then for y in s[t][i][2:] if y not in of]):
                    out[t, i] = [*of[:2], *dict.fromkeys(more), *of[2:]]
    return out


def _rows_kept(db, pid):
    return {t: {r["id"]: r for r in db.execute(f"SELECT * FROM {t} WHERE profile_id=?", (pid,))} for t in BY_MED}


class _State:
    """How things are with what hangs on the profile's medications: by ({its key: a medication}, of medications.whole's meds), where (_where), came and
    titles ({a record's id: the key, and the name, it came in under}), newest (_came_as, by bodies too), lost (the records in doubt), rows (_hanging's) and sets
    ({(table, id): what each was set on (_set_on)}), mine ({a record's id: the {"key", "name"} the person has given it}), within ({a
    record's id that's joined into another: the medication that one's of}; came and titles have those too that something was set on, or
    more has), called (_called's, where there are records in doubt). ok: whether the records can be put
    together."""

    def __init__(self, db, meds, lost, rows, sets=None, mine=None, bodies=None, more=(), called=()):
        from . import medications
        self._db, self.called = db, dict(called)
        self.meds, self.ok, self.lost, self.rows, self.sets = list(meds or ()), meds is not None, lost, rows, sets or {}
        self.mine, self._today = mine or {}, None
        self.by, self.where = {m["key"]: m for m in self.meds}, _where(self.meds)
        self.within = {i: m for m in self.meds for i in m.get("within", ())}
        self.newest, self.came, self.titles = _came_as(db, self.where, bodies, {*_ids(self.sets), *more, *self.within} - {*lost})
        self.own = {medications.med_key(m["name"]): m for m in self.meds if medications.is_own(m["key"])}   # (a side effect is linked by name)

    def med(self, at, row):
        """The medication the row at ((table, id)) is kept by, or None."""
        return self.by.get(row["key"]) or (self.own.get(row["key"]) if at[0] == "journal" else None)

    def joined(self, key, now):
        """{a record's id: the {"key", "name"} the person gave it} of those gone since (now: _where then) that the person had made one with this
        medication: not one that had the name alone, where what has it now had another, or one that can't be told."""
        here = [i for i, m in now.items() if m["key"] == key]
        if here and not any(i in self.where and self.where[i]["key"] == key and i not in self.lost for i in here):
            return {}
        return {i: x for i, x in self.mine.items() if x["key"] == key and i in self.came and i not in now}

    def able(self, at, row):
        """Whether a schedule line would remind, or be due, where it isn't paused: its medication is shown and taken (not on hold, nor stopped
        today by a press), and it hasn't ended by the person's own day, as the phone's reminders have it (phone_reminders.py)."""
        from . import med_reminders, phone, settings
        m = self.med(at, row)
        if self._today is None:
            day = readable(lambda: settings.local_now(self._db, phone.person_id(self._db)).date())   # (else over wherever the person is)
            self._today = (day or (datetime.now(timezone.utc) - timedelta(days=1)).date()).isoformat()
        return m is not None and not m.get("hidden") and not m.get("held") and med_reminders.stopped_at(m) is None \
            and str(readable(lambda: med_reminders.ends(row["body"], m)[0]) or "9") >= self._today


def _hanging(kept):
    """{(table, id): {"at": the medication's key or name it's kept by, "key", "body", "paused", "remind", "print", "mine": whether the person made it, no file}} of the rows (kept: _rows_kept's) that
    hang on a medication and can be read; the last four of a schedule line."""
    out = {}
    for t, x in kept.items():
        for i, r in x.items():
            b = readable(lambda r=r: records._dec(r["body"]))
            if isinstance(b, dict) and not b.get("own") and isinstance(at := b.get(BY_MED[t]), str) and at:
                out[t, i] = {"at": at, "key": _key(t, at), "body": b, **({"paused": r["paused"], "remind": r["remind"], "print": _of(t, r), "changed": r["changed"], "mine": r["created_by"] is not None} if t == "med_reminders" else {})}
    return out


def hanging(db, pid, note=True):
    """How things are (_State) before what can change a medication's name, make it stop or start it again: for phone_lines.told(). note: what's been set on a
    medication since the last such change is noted with an import here."""
    from . import medications
    kept, others, lost = _rows_kept(db, pid), _others(db, pid, None), set()
    got = readable(lambda: medications.whole(db, pid, lost=lost))
    sets = _known(db, pid, others)
    new = _still_unsaid(others, sets, kept, got[0], got[2], lost) if got else {}
    if note and got and others:
        if new:
            last = others[k := max(others)]
            last["of"] = {t: {**(last["of"] or {}).get(t, {}), **new.get(t, {})} for t in {*(last["of"] or {}), *new}}
            _note(db, k, last)
        _all_say(db, others)
    return _State(db, got and got[0], lost, _hanging(kept), {**sets, **{(t, i): of for t, x in new.items() for i, of in x.items()}}, _mine(got[1] if got else (), others),
                  called=_called(db, pid) if lost else ())


def _called(db, pid, but=(), more=()):
    """{a correction's id: (the name it gives, that of the record it's of)} of the profile's renames that can be read, and of its joins of records
    (None, whether that's hidden which it's into: then it joins nothing): without those in but, and with the rows in more."""
    rows = [(r["id"], r) for r in db.execute("SELECT id, target, action, value FROM edits WHERE profile_id=? AND action IN ('rename', 'merge', 'hide')", (pid,))
            if r["id"] not in but] + [(-n, x) for n, x in enumerate(more, 1)]
    out, hidden = {}, {r["target"] for _, r in rows if r["action"] == "hide"}
    for i, r in rows:
        v = readable(lambda r=r: records._dec(r["value"])) if r["action"] == "rename" else None
        if r["action"] == "merge":
            out[i] = None, r["target"] in hidden
        elif isinstance(v, dict) and isinstance(v.get("title"), str):
            out[i] = v["title"], v["was"].get("title") if isinstance(v.get("was"), dict) else None
    return out


def lost_names(was, now):
    """{the key: the name} of what a change (was, now: _State's) has taken away, that couldn't be seen: what corrections gave, or records came in under
    (but one that was seen with its medication), or were called till a correction that's new; none that a correction gives by now."""
    from . import medications
    gave = [x[0] for i, x in was.called.items() if i not in now.called] + [x[1] for i, x in now.called.items() if i not in was.called]
    names = [x for x in gave if isinstance(x, str)] + [x for i, x in was.titles.items() if was.came[i] != now.came.get(i) and (i in was.lost or i not in was.where)]
    gives = {medications.med_key(x[0]) for i, x in now.called.items() if i not in was.called and x[0]}
    return {k: x for x in names if (k := medications.med_key(x)) not in gives}


def _mine(fixes, notes):
    """{a record's id: {"key", "name"}} by the person's own renames, no import's (fixes: medications.whole's corrections; notes: the imports')."""
    from . import medications
    theirs = {i for n in notes.values() for i in n["brought"].get("edits", {})}
    return {i: {"key": medications.med_key(x["value"].get("title")), "name": x["value"].get("title")} for x in fixes if x["action"] == "rename" and x["id"] not in theirs for i in x["ids"]}


def unsure(db, rest, pid):
    """Of a profile whose records can't all be read (rest: a database with what can): {a correction's id: the records it's of}, of each that
    can't be read and may say which medication a record is of; None: the records that can't be read, where there are any; and (a correction's id, those of
    the joins between): the records that are joined into one of another kind that it's of, as they're by themselves again while that's hidden, or (None,
    the join's id) into one that can't be read."""
    from . import edits, medications
    gone = {t: {r["id"]: r for r in db.execute(f"SELECT {columns} FROM {t} WHERE profile_id=?", (pid,))}
            for t, columns in (("edits", "id, target, action, other"), ("events", "id"))}
    joins = [r for r in gone["edits"].values() if r["action"] == "merge"]
    for t, x in gone.items():
        for (i,) in rest.execute(f"SELECT id FROM {t}"):
            x.pop(i, None)
    out = {None: set(gone["events"])} if gone["events"] else {}
    events = medications.raw(rest, pid)["events"] if gone["edits"] or gone["events"] and joins else ()
    by, others = _by_target(events)
    for i, r in gone["edits"].items():   # (whose it is, and what it does, is kept in plain)
        of = by.get(r["target"], set()) | by.get(r["other"], set())
        if r["action"] in ("kind", "kind_rule") or of and r["action"] in ("rename", "hide", "merge"):
            out[i] = of
        ways = [((i,), r["target"])] if r["action"] == "hide" else []
        for way, h in ways:   # (it grows by those joined into one that's joined)
            for x in joins:
                if x["target"] in others.get(h, ()) and x["id"] not in way and len(ways) < 1000:
                    ways.append(((*way, x["id"]), x["other"]))
                    if by.get(x["other"]):
                        out[ways[-1][0]] = by[x["other"]]
    return {**out, **(_joined_unread(joins, events) if gone["events"] else {})}


def _by_target(events):
    """Of these records: ({what a correction of one of a medication has as its target: their ids}, {that of another: all it has})."""
    from . import edits, medications
    by, others = collections.defaultdict(set), {}
    for e in events:
        hashes = {edits.target_hash(k) for k in edits.keys_of(e)}
        for h in hashes:
            if e.get("k") in medications.MED_KINDS:
                by[h].add(e["id"])
            else:
                others[h] = hashes
    return by, others


def _joined_unread(joins, events):
    """unsure()'s of the joins that are into none of these records (events), so perhaps into one that can't be read."""
    by, others = _by_target(events) if joins else ({}, {})
    return {(None, x["id"]): by[x["other"]] for x in joins if by.get(x["other"]) and x["target"] not in by and x["target"] not in others}


def in_doubt(unsure, but=()):
    """The records that nothing that can be read says the medication of (unsure: unsure()'s), without the corrections in but; and 0,
    which stands for one that isn't known (_set_on). None where all can be told."""
    return {i for k, ids in unsure.items() if not {*(k if isinstance(k, tuple) else (k,))} & {*but} for i in (0, *ids)}


def _unread(db, sets, names, lost):
    """The records that can't be told the medication of: those in doubt now (lost: in_doubt's), and of those in sets (each _set_on's) the ones
    gone with nothing of them read (names: {record's id: its medication})."""
    ids = {x for of in sets for x in of[2:] if isinstance(x, int)}
    odd = {x for x in ids if x not in names and x not in lost}
    for ch in records._chunks([x for x in odd if abs(x) < 2 ** 63]):
        odd -= {i for (i,) in db.execute(f"SELECT id FROM events WHERE id IN ({','.join('?' * len(ch))})", ch)}
    return odd | {0, *lost}


def _set_on(kept, meds, hides, first=None, lost=()):
    """{table: {id: [the key and the name of the medication, then its records, oldest first]}} of rows kept by a medication's name
    (kept: {table: {id: row}}), as the medications (meds: medications.whole's) are now; [] for one that's kept by no medication's. A
    hidden record isn't of what it was set on, nor those a medication is told to go without ("without"). first: {(table, id): the
    name a row was kept by, where that's another by now}. lost: the records in doubt (in_doubt), where there are any: it can have been set on
    one of them too, which 0 says in their place."""
    from . import medications
    by, out = {m["key"]: m for m in meds}, {}
    for t, x in kept.items():
        for i, r in x.items():
            b = readable(lambda r=r: records._dec(r["body"]))
            of = b.get(BY_MED[t]) if isinstance(b, dict) and not b.get("own") else None
            if not isinstance(of, str) or not of:
                continue
            m = by.get(key := _key(t, (first or {}).get((t, i), of)))
            ids = [i_ for i_ in medications.ids_of(m) if i_ not in m.get("without", ())] if m else []
            seen = [i_ for i_ in ids if i_ not in hides]
            if lost and (ids or not m):
                out.setdefault(t, {})[i] = [key, m["name"] if m else of if t == "journal" else str(b.get("name") or of), *(i_ for i_ in seen if i_ not in lost), 0]
                continue
            out.setdefault(t, {})[i] = [m["key"], m["name"], *(seen or ids)] if ids else []
    return out


def _its(of, ids, came):
    """Whether one of these records (ids) is one that a row was set on (of: _set_on's), or came in under the name of one: one name is one medication
    (came: _came_as')."""
    from . import medications
    names = {medications.med_key(x) if isinstance(x, str) else came.get(x) for x in of[2:]} - {None}
    return any(i in of[2:] or came.get(i) in names for i in ids)


def without(db, pid, iid):
    """The medications (medications.whole's) without the records that import iid has just brought."""
    from . import medications
    raw, *more = medications.kept(db, pid)
    return medications.whole(db, pid, given=({**raw, "events": [e for e in raw["events"] if e["imp"] != iid]}, *more))[0]


def followed(db, pid, iid, before):
    """What hangs on the medications (before: without's) that import iid has given another name in place goes along (medications.follow), but as
    parted has it. -> what moved"""
    from . import medications
    after, fixes, _ = medications.whole(db, pid)
    theirs = {i for n in _others(db, pid, None).values() for i in n["brought"].get("edits", {})}
    new = [i for (i,) in db.execute("SELECT id FROM edits WHERE profile_id=? AND created_by IS NULL", (pid,)) if i not in theirs]   # (this file's, just saved)
    return parted(db, pid, before, after, fixes, min(new, default=1 << 62) - 1, medications.follow(db, pid, before, after=after),
                  first={i: medications.med_key(b["body"].get("title")) for i, b in _put_back(db, iid).items()})[0]


def parted(db, pid, before, after, fixes, last, moved, own=False, lost=(), doubted=(), first=None):
    """An export's corrections (those with ids after last, of fixes) have renamed medications (before, after: medications.whole's), and
    medications.follow has moved what hangs on each (moved: its answer). Where one that imports had made of two is parted by that, each
    row goes by what it was set on (_place), and one that none of the medication's records are of stays by its name. So does what hangs on a hidden
    one, till it's shown (shown); and what a file would take along with a newer record alone, where one it was set on is still listed under the old name.
    first: {a record's id: the key of the name it came in under, where that's another by now}. own: by the person's
    own rename, or its undoing. lost: the records in doubt by now (in_doubt), and doubted: those
    before, where what hangs on each goes by what it was set on whatever could be read of the medications. Whether a line may remind where it goes,
    and what's said, is phone_lines.told()'s. -> (moved as it is then, {(its table, id): a record of the medication it went to})."""
    from . import medications
    others, there, where = _others(db, pid, None), {m["key"]: m for m in after}, _where(after)
    kept, took = _rows_kept(db, pid), {}
    ways = {(MOVED[k], x[0]): x[1:] for k, xs in moved.items() for x in xs}
    others[max(others, default=0) + 1] = {"of": {}, "hung": None, "moved": {MOVED[k]: {x[0]: x[1:] for x in xs} for k, xs in moved.items()},   # (this one's)
                                          "brought": {"edits": {x["id"]: "" for x in fixes if x["id"] > last}}}
    known = _known(db, pid, others)
    came, hidden = _came_as(db, where, more=_ids(known)), {k for k, m in there.items() if m.get("hidden")}
    given = _own_names(db, pid, others.values())
    was = {x: way[0] for x, way in ways.items()}
    unsaid = _set_on(kept, before, {i: None for m in before for i in m.get("away", ())}, was, lost)
    unread = _unread(db, known.values(), where, lost)
    homes, on = {}, collections.defaultdict(list)   # on: {a medication's key: what was kept by it}
    for t, x in unsaid.items():
        for i, now in x.items():
            if of := known.get((t, i), now):
                on[now[0] if now else _key(t, was.get((t, i), of[0]))].append((t, i, of))
    for m in before:
        to, ids = where.get(medications._newest(m)), medications.ids_of(m)
        whole = len({where[i]["key"] for i in ids if i in where}) < 2 or len({(first or {}).get(i, came[1].get(i)) for i in ids}) < 2
        listed = {i for i in ids if not own and where.get(i, {}).get("key") == m["key"] and i not in where[i].get("away", ())}
        away = to and m.get("hidden") == "records" and to["key"] != m["key"] and there.get(m["key"], m).get("hidden") == "records" and not (own and to.get("hidden"))   # (a record that comes in now can show the name it has then)
        for t, i, of in on[m["key"]]:
            if away or whole and not lost and not doubted:
                if (t, i) in was and (away or listed & {*of[2:]} or 0 not in of and not _its(of, ids, came[1])):
                    homes.setdefault(t, {})[i] = (ways[t, i][1], was[t, i])
                continue
            if not (goes := _place(m["key"], of, where, there, hidden, given, lambda: came, unread)):
                continue
            at = records._dec(kept[t][i]["body"])[BY_MED[t]]
            if _key(t, at) != goes["key"]:
                home = was.get((t, i))   # (as it was worded)
                homes.setdefault(t, {})[i] = (at, home if home and _key(t, home) == goes["key"] else goes["name"] if t == "journal" else goes["key"])
            took[t, i] = next((r for r in reversed(goes.get("of") or ()) if isinstance(r, int)), None)
    medications.back(db, pid, {k: [[i, home, at] for i, (at, home) in homes.get(t, {}).items()] for k, t in MOVED.items()})
    final = {}
    for k, t in MOVED.items():
        ends = {i: [way[0], way[1]] for (t_, i), way in ways.items() if t_ == t}
        for i, (at, home) in homes.get(t, {}).items():
            ends[i] = [ends.get(i, [at])[0], home]
        if xs := [[i, *way] for i, way in ends.items() if way[0] != way[1]]:
            final[k] = xs
    return final, took


def _moves(was, now):
    """What of the rows (_hanging's, before and after) hangs on another medication by now, as medications.follow gives it."""
    return {k: xs for k, t in MOVED.items() if (xs := [[i, r["at"], now[t_, i]["at"]] for (t_, i), r in was.items() if t_ == t and now.get((t_, i), r)["at"] != r["at"]])}


def corrected(db, pid, was, actions, eid=None, gone=None):
    """The person has renamed or hidden a medication's record, or changed its day (actions: the one; correction eid), or has taken such a correction back, or a
    file's that joined two records, with those that go with it (eid None; actions: of all of them; gone: their edits.moved). What hangs on a
    medication that's two by that goes by what it was set on, as at an import (parted), and what hung on a hidden one
    goes with it as it's shown (shown). was: hanging()'s. The correction keeps what it moved, and the lines it stopped or paused, for its taking back.
    -> what's to be said (phone_lines.told)."""
    from . import medications
    lost, memory = set(), {} if eid is None else None
    after, fixes, _ = medications.whole(db, pid, lost=lost)
    if "rename" in actions:
        if eid is None:
            medications.back(db, pid, still(gone, was, after))
        medications.follow(db, pid, was.meds, gone_only=eid is None, after=after)
        parted(db, pid, was.meds, after, fixes, max((x["id"] for x in fixes), default=0) if eid is None else eid - 1, _moves(was.rows, _hanging(_rows_kept(db, pid))),
               own=True, lost=lost, doubted=was.lost)
    if actions & {"hide", "merge"} and eid is None:
        shown(db, pid)
    held = [gone] if eid is None else []
    if held and "hide" in actions:   # (each of a medication's records is hidden by itself: together they're one change)
        held += [readable(lambda v=v: records._dec(v)["moved"]) for (v,) in db.execute("SELECT value FROM edits WHERE profile_id=? AND action='hide'", (pid,))]
    for x in held:
        for i, ids, left in readable(lambda x=x: _stopped(x["paused"])) or ():
            memory.setdefault(i, []).append((ids, left))
    notes, stopped, moved = phone_lines.told(db, pid, was, "own", memory)
    if eid is not None:
        from . import edits
        edits.moved(db, pid, eid, {**moved, **({"paused": stopped} if stopped else {})})
    return notes


def shown(db, pid):
    """The person has shown a record again: what hung on it when it was hidden, by a name that no medication shown has, goes with it."""
    from . import medications
    others, lost = _others(db, pid, None), set()
    if not others or (got := readable(lambda: medications.whole(db, pid, lost=lost)[0])) is None:
        return
    known, there, where, homes = _known(db, pid, others), {m["key"] for m in got}, _where(got), {}
    hidden, own, came = {m["key"] for m in got if m.get("hidden")}, _own_names(db, pid, others.values()), _came_as(db, where)
    unread = _unread(db, known.values(), where, lost)
    for (t, i), r in _hanging(_rows_kept(db, pid)).items():
        if r["key"] not in there - hidden and any(y in where for y in (known.get((t, i)) or [])[2:]):
            m = _place(r["key"], known[t, i], where, there, hidden, own, lambda: came, unread)
            if m and m["key"] in there - hidden:
                homes.setdefault(t, []).append([i, m["name"] if t == "journal" else m["key"], r["at"]])
    medications.back(db, pid, {k: homes.get(t, []) for k, t in MOVED.items()})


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

NONE = {"brought": {}, "made": {}, "used": {}, "replaced": [], "removed": [], "moved": {}, "hung": None, "of": None, "stopped": [], "named": {}}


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
    if "of" in note:   # (each medication once, as _note writes them)
        sets = note["of"]["sets"]
        need(all(isinstance(x, list) and (not x or len(x) > 2 and all(isinstance(y, str) for y in x[:2]) and all(type(y) in (int, str) for y in x)) for x in sets))
        need(all(type(n) is int and 0 <= n < len(sets) for x in note["of"]["rows"].values() for n in x.values()))
        out["of"] = {t: {int(i): sets[n] for i, n in x.items()} for t, x in note["of"]["rows"].items() if t in BY_MED}
    out["stopped"] = _stopped(note.get("stopped", []))
    need(all(isinstance(k, str) for k in note.get("named", {}).values()))
    out["named"] = {int(i): k for i, k in note.get("named", {}).items()}
    return out


def _stopped(items):
    """[(a schedule line's id, its medication's records then, its print as it was left)] of the lines a change stopped or paused (phone_lines.told), or one of BROKEN."""
    if not all(type(i) is int and all(type(x) is int for x in ids) and isinstance(left, str) for i, ids, left in items):
        raise ValueError("not what was stopped")
    return items


def _note(db, iid, note):
    if note["of"] is not None:
        sets = {}
        note = {**note, "of": {"rows": {t: {i: sets.setdefault(tuple(m), len(sets)) for i, m in x.items()} for t, x in note["of"].items()}, "sets": list(sets)}}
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


def in_use(db, pid, iid):
    """(history.in_use's answer, None); (None, what still_named() finds the import's documents by once it's gone) where the profile's
    records can't be put together: [(how a sentence names it, the keys of its record, those keys' hashes)] and the documents' ids. A
    record of the import's that can't be read counts as one that shows a document, by its key's hash; with no hash either, by nothing."""
    from . import documents, edits, history
    ids = {r[0] for r in db.execute("SELECT id FROM documents WHERE import_id=? AND profile_id=?", (iid, pid))}
    if not ids:
        return None, None
    try:
        records.document_list(db, pid)
        return history.in_use(db, pid, iid), None
    except BROKEN:
        pass   # (asked of what can be read, then)
    out = []
    for r in db.execute("SELECT body, detail, key_hash FROM events WHERE import_id=?", (iid,)).fetchall():
        if r["detail"] is None or (shows := _shows(documents, r["detail"])) is not None and shows not in ids:
            continue
        body = readable(lambda r=r: records.body_of(r["body"])) or {}
        keys = set(readable(lambda body=body: edits.keys_of(body)) or ()) if body else set()
        title = body.get("title")
        out.append((history._document_said(title.strip() if isinstance(title, str) else ""), keys, {r["key_hash"], *records.key_hashes(db, keys).values()} - {None, ""}))
    return None, (out, ids)


def _shows(documents, detail):
    """The id of the document that a record's details (as kept) link to, "" for none; None where they can't be read."""
    d = readable(lambda: records._dec(detail))
    if not isinstance(d, dict):
        return None
    at = documents.DOC_URL.search(d["url"]) if isinstance(d.get("url"), str) else None
    return at.group(1) if at else ""


def still_named(db, pid, named):
    """Why a document of an import that's gone already (named: in_use()'s) is still named by something that's left, in history's words,
    or None: asked row by row, as history._still_named asks it of records that can all be read. A row that can't be read says nothing,
    so damage alone never holds an undo. A key that a record left has too, by its hash where that can't be read, isn't one of theirs if that
    one shows a document itself."""
    from . import documents, edits, history
    named, ids = named
    left, hashed, linked = {}, {}, set()   # {a key that's left, or its hash: whether a record with it shows a document}
    for r in db.execute("SELECT body, detail, key_hash FROM events WHERE profile_id=?", (pid,)).fetchall():
        keys = readable(lambda r=r: edits.keys_of(records.body_of(r["body"])))
        shows = _shows(documents, r["detail"]) if r["detail"] is not None else None
        linked.add(shows)
        for k in keys or ():
            left[k] = left.get(k) or bool(shows)
        if keys is None and r["key_hash"]:
            hashed[r["key_hash"]] = hashed.get(r["key_hash"]) or bool(shows)
    unknown = next((name for name, keys, hashes in named if not keys and not hashes), None)

    def find(k):
        if not isinstance(k, str) or not k or left.get(k) or hashed.get(h := records.key_hashes(db, [k]).get(k)):
            return None
        return next((name for name, keys, hashes in named if k in keys or h in hashes), None if k in left or h in hashed else unknown)

    for (body,) in db.execute("SELECT body FROM cost_bills WHERE profile_id=?", (pid,)).fetchall():
        if name := find(readable(lambda body=body: records._dec(body).get("file"))):
            return history.UNDO_BILL.format(name)
    for (meta,) in db.execute("SELECT meta FROM imports WHERE profile_id=?", (pid,)).fetchall():
        for p in readable(lambda meta=meta: list(records.meta_of(meta)["outOfPocket"]["payments"])) or ():
            if name := find(p.get("receipt") if isinstance(p, dict) else None):
                return history.UNDO_RECEIPT.format(name)
    if ids & linked:
        return history.UNDO_LINKED.format(history._document_said(None))
    for r in db.execute("SELECT target_key, other_key FROM edits WHERE profile_id=? AND action='merge'", (pid,)).fetchall():
        one, two = (readable(lambda x=x: crypto.dec(x)) for x in r)
        if name := find(one) if two in left else find(two) if one in left else None:
            return history.UNDO_MERGED.format(name)
    return None


class _Plan:
    """What undoing import iid does: gone ({table: {id: row}}, to delete), back ([(table, row, the id it takes the place of, or
    None)]), stays ({table: ids} of what it brought or changed and the person did since) and moved (the other imports' notes
    that change, {id: note}). Of what it left and can't be read any more ({table: ids}): lost goes, unread stays. perhaps ({table:
    ids}): what stays as something that can't be read may use it."""

    def __init__(self, db, pid, iid, note):
        self.db, self.pid, self.iid, self.note = db, pid, iid, note
        self.gone, self.back, self.stays, self.moved, self._now, self._ones = {}, [], {}, {}, {}, {}
        self._notes, self._later, self._seen, self.lost, self.unread, self.perhaps, self.bared = None, None, {}, {}, {}, {}, set()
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

    @property
    def later(self):
        """The later imports whose notes can't be read."""
        if self._later is None:
            self._later = {i for (i,) in self.db.execute("SELECT id FROM imports WHERE profile_id=? AND id>? AND note IS NOT NULL AND origin='upload'", (self.pid, self.iid))} - self.others.keys()
        return self._later

    def _perhaps_later(self, t, i, r):
        """Whether r, a row of t that this import left as its row i, may be one that a later import brought again or was read with, where that
        one's note can't be read to tell. A row under the number it had is this import's still, where SQLite gives no number twice."""
        if not self.one(t) or not self.later:
            return False
        made = self.db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
        return r["id"] != i or "AUTOINCREMENT" not in made.upper() or t in AT_REVIEW and r["import_id"] == self.iid and bool(r["used"])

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
        query, args = _all(self.db, self.pid, t)
        r = self.db.execute(f"{query} AND id=?", (*args, i)).fetchone() if abs(i) < 2 ** 63 else None
        now = readable(lambda: _of(t, r)) if r is not None else None
        if now == left:
            return dict(r)
        if self.one(t):   # (one put back where its id was another's by then)
            if t not in self._now:
                self._now[t] = {readable(lambda x=x: _of(t, x)): dict(x) for x in self.db.execute(query, args)}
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
        goes = not self._perhaps_later(t, i, r) and _untouched(t, r, self.iid, self.db.execute("SELECT at FROM imports WHERE id=?", (self.iid,)).fetchone()[0])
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
        if found is not None and self._perhaps_later(t, i, found):
            self.perhaps.setdefault(t, set()).add(found["id"])
        elif found is not None and row is None:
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
        if self.gone.get("doc_tags") and any(self._tags_unread(t) for t in ("doc_catalog", "doc_rules")):
            self.perhaps["doc_tags"] = set(self.gone.pop("doc_tags"))

    def linked(self):
        """What goes that a document can be linked to: a link to it goes too, as when it's deleted by hand."""
        return [{"type": kind, "id": i} for t, kind in LINKED.items() for i, r in self.gone.get(t, {}).items()
                if t != "med_entries" or readable(lambda r=r: records._dec(r["body"]).get("own"))]

    def _links(self):
        """A link that goes so isn't said to stay."""
        from . import doccat
        links = [x["doc_links"] for x in (self.stays, self.unread, self.perhaps) if x.get("doc_links")]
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

    def _tags_unread(self, t):
        """Whether a row of t that stays can't be read to say which tags it holds, and may hold one of this import's: not one that an earlier
        import brought and that hasn't been written since (doccat.put and docrules.change say when), as it's older than they are. One
        that a later import brought may: its file can have named a tag that was here."""
        for r in self.db.execute(f"SELECT id, body, changed FROM {t} WHERE profile_id=?", (self.pid,)):
            if r["id"] in self.gone.get(t, {}) or readable(lambda r=r: list(records._dec(r["body"]).get("tags") or ())) is not None:
                continue
            if r["changed"] is not None or not any(k < self.iid and r["id"] in other["brought"].get(t, {}) for k, other in self.others.items()):
                return True
        return False

    def _bared(self, goes):
        """Of each medication of one's own that stays as the person changed it: the schedule and the doses the file brought for it, which
        go (goes: as it will be, else as it is), in words."""
        of, out, today = {}, [], (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()   # (over wherever the person is)
        for i in sorted(self.stays.get("med_entries", ())):
            r = self.db.execute("SELECT body FROM med_entries WHERE id=?", (i,)).fetchone()
            b = readable(lambda r=r: records._dec(r["body"])) if r else None
            if isinstance(b, dict) and b.get("own") and isinstance(b.get("key"), str):
                of[b["key"]] = b, {"med_reminders": [], "med_doses": []}
        for t in ("med_reminders", "med_doses") if of else ():
            for r in self.gone.get(t, {}).values():
                x = readable(lambda r=r: records._dec(r["body"]))
                if isinstance(x, dict) and isinstance(x.get("med"), str) and x["med"] in of:
                    of[x["med"]][1][t].append((r, x))
        left = {str(readable(lambda body=body: records._dec(body)["med"])) for i, body in self.db.execute("SELECT id, body FROM med_reminders WHERE profile_id=?", (self.pid,))
                if i not in self.gone.get("med_reminders", {})} if any(lines["med_reminders"] for _, lines in of.values()) else ()
        for key, (b, went) in of.items():
            lines, doses = went["med_reminders"], len(went["med_doses"])
            if not lines and not doses:
                continue
            from . import phone_meds, phone_review as pr
            self.bared.add(key)
            whose, part = "its" if len(of) == 1 and list(filter(None, (*self.stays.values(), *self.perhaps.values()))) == [self.stays["med_entries"]] else f"{pr.quoted(phone_meds.called({'name': b.get('name'), 'own': b}))}'s", key in left
            what = _and([*([f"{'part of ' if part else ''}{whose} schedule"] if lines else []),
                         *([f"{'' if lines else whose + ' '}{doses:,} {WORDS['med_doses'][doses > 1]}"] if doses else [])])
            one = bool(lines) + doses == 1
            rang = not part and any(r["remind"] and not r["paused"] and not x.get("asneeded") and min(str(x.get("until") or "9"), str(not b.get("again") and b.get("stop") or "9")) >= today
                                    for r, x in lines)
            out.append(f"{what[0].upper()}{what[1:]} came from the file and " + (("goes" if one else "go") if goes else "is gone" if one else "are gone")
                       + ((", so it won't remind any more" if goes else ", so it no longer reminds") if rang else "") + ".")
        return " ".join(out)

    def renames(self):
        """Whether it can change what medications there are, or what's set on them; else nothing's to be said of them."""
        from . import medications
        return self.note["hung"] is not None or any(self.gone.get(t) for t in ("edits", "med_entries", "med_reminders")) or any(t in BY_MED or t == "edits" for t, *_ in self.back) \
            or any(readable(lambda b=b: records._dec(b).get("k")) in (None, *medications.MED_KINDS) for (b,) in self.db.execute(
                "SELECT body FROM events WHERE import_id=? OR id IN (SELECT event_id FROM sync_changes WHERE import_id=?)", (self.iid, self.iid)))

    def said(self, goes=False):
        """What stays, in words, or None, with what goes of it (_bared); goes: as it will be, and what goes with it as it can't be read."""
        hung = {t: ids & self.stays.get(t, set()) for t, ids in self.lost.items()}   # (_settle kept it)
        return " ".join(x for x in (
            _said({t: ids - hung.get(t, set()) for t, ids in self.stays.items()}, "You changed or used part of what this import brought, and that stays: {}."),
            _said(self.perhaps, "Something that can't be read may use part of what this import brought, and that stays: {}."),
            self._bared(goes),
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
    """What undoing import iid would leave of what it brought, and make of what's set on a medication: (phone_lines.listed()'s notes, as one text, or None). None
    where there's nothing, or its note can't be read; that it can't be undone, where what it changed in place can't be put back (cant_put_back). It closes
    no list and no review: where damage is in the way of saying it, that's what it says. The person's own Only me items are counted: right on a phone, with one person. A server mustn't take that over as it is, as
    every member of a profile sees its history."""
    try:
        if cant_put_back(db, iid):
            return phone_lines.listed([], CANT_SAID), CANT_SAID
        plan = _Plan(db, pid, iid, noted(db, iid))
        stays = plan.said(goes=True)
        notes = phone_lines.listed(_then(db, pid, iid, plan), stays)
    except Unreadable:
        notes = []
    except Exception as e:   # weakened: only damage is said so, and all else is raised again
        from .phone_damage import of_damage
        if not of_damage(e):
            raise
        notes = phone_lines.listed([], UNREAD_SAID)
    return notes, phone_lines.joined(notes)


def cant_put_back(db, iid):
    """Whether something that import iid changed in place can't be put back as it was (sync.unapply): what's kept of that can't be read, or what the
    next import of the same found. Of a lab report all later ones count, as it goes back row by row (sync._rows_back)."""
    def kept(sealed, event):
        v = readable(lambda: records._dec(sealed))
        if not isinstance(v, dict) or not event and not {"path", "key", "entry"} <= v.keys():
            return None
        return None if event and (not isinstance(v.get("body"), dict) or "detail" not in v or not isinstance(v["detail"], (dict, type(None)))
                                  or not isinstance(v.get("results") or [], list)) else v
    for r in db.execute("SELECT id, event_id, meta_import, previous FROM sync_changes WHERE import_id=?", (iid,)).fetchall():
        event = r["event_id"] is not None
        if (own := kept(r["previous"], event)) is None:
            return True
        of = "event_id" if event else "meta_import"
        for x in db.execute(f"SELECT previous FROM sync_changes WHERE {of}=? AND id>? ORDER BY id", (r[of], r["id"])):
            if (later := kept(x["previous"], event)) is None:
                return True
            if not isinstance((own["detail"] or {}).get("rows"), list) if event else (later["path"], later["key"]) == (own["path"], own["key"]):
                break
    return False


def take_back(db, pid, iid, note):
    """In import iid's Undo, before anything else of it goes: what note (noted()'s) says it brought and changed. -> (what stays,
    in words, or None; for settle(): the medications of one's own that says what goes of, or None where it changes no medication)."""
    plan = _Plan(db, pid, iid, note)
    renames, files = plan.renames(), [(t, r) for t in FILES for r in plan.gone.get(t, {}).values()]
    for t, rs in plan.gone.items():
        db.executemany(f"DELETE FROM {t} WHERE id=?", [(i,) for i in rs])
    for t, row, instead in plan.back:
        _put(db, pid, t, row, instead)
    for i, value in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action='rename'", (pid,)).fetchall() if note["moved"] else ():
        ways = _ways([value := readable(lambda value=value: records._dec(value))])   # the person's own renames of what this one named
        if ways and _came_from(ways, note["moved"]):
            value["moved"] = {**{k: xs for k, xs in value["moved"].items() if k not in MOVED}, **{k: [[i, *way] for i, way in ways[t].items()] for k, t in MOVED.items() if ways.get(t)}}
            db.execute("UPDATE edits SET value=? WHERE id=?", (records._enc(value), i))
    for i, other in plan.moved.items():
        _note(db, i, other)
    from . import doccat
    for ref in plan.linked():
        doccat.drop_links(db, pid, ref=ref)
    if plan.gone or plan.back:
        labmap._settled(db, pid)   # the records as charted changed, and a review waiting plans its lab names again
    _drop_files(db, pid, files)
    return plan.said(), plan.bared if renames else None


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
        if table == "settings":
            from . import phone
            row["profile_id"], row["user_id"] = (None, phone.person_id(db)) if row.get("key") == "units" else (pid, None)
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


def _own_names(db, pid, notes):
    """The keys of the names the person has given, by no import (notes: theirs)."""
    from . import medications
    theirs = {i for n in notes for i in n["brought"].get("edits", {})}
    return {medications.med_key(x["title"]) for i, v in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action='rename'", (pid,))
            if i not in theirs and isinstance(x := readable(lambda v=v: records._dec(v)), dict) and x.get("title")}


def _place(at, of, names, there, hidden, own, came, unread=()):
    """The medication ({"key", "name", "of": which of those records are its}) that a row kept by the key at goes to, by what it was set on (of:
    _set_on's); None where that can't say. names: {record's id: the medication it's of now, or was by the name it came in under if it's gone}; own:
    _own_names'; came(): _came_as'. unread: the records that can't be told the medication of (_unread): with none but those it stays by the name it
    was set on."""
    from . import medications
    known = [x for x in of[2:] if x not in unread]
    sets, its = {}, set()   # sets: the newest first; its: those that are its own, not another by its name

    def another(k):
        """Whether what has the name k now came in under another, by an import's rename."""
        return k not in own and not any(m["key"] == k and i not in unread and came()[1].get(i) == k for i, m in names.items())
    for x in reversed(known):
        if m := {"key": medications.med_key(x), "name": x} if isinstance(x, str) else names.get(x):
            if m["key"] not in there or x not in came()[1] and another(m["key"]):   # (one that's gone, of a medication that has another name by now)
                since = None if len(known) < len(of) - 2 else came()[0].get(m["key"])
                its.update([since["key"]] if since else ())
                m = since or m
            else:
                its.add(m["key"])
            sets.setdefault(m["key"], {"key": m["key"], "name": m["name"], "of": []})["of"].insert(0, x)
    named = lambda k: next((m for m in names.values() if m["key"] == k), None)   # noqa: E731
    if not sets:
        home = {"key": at, "name": at} if at in own else {"key": of[0], "name": of[1]}
        return (named(home["key"]) or home if home["key"] in there else home) if len(known) < len(of) - 2 else None
    here = [k for k in sets if k in there and k in its]
    here = [k for k in here if k not in hidden] or here
    if at in here and at in own:   # the person's own rename took it along
        return sets[at]
    if of[0] in here or of[0] in sets and of[0] not in there and (at == of[0] or not here):
        return sets[of[0]]
    if not here:   # (all it was set on is gone: it stays, and another that has the name isn't it)
        return named(at) if at in there else {"key": at, "name": at}
    return sets[here[0]]


def _homes(db, pid, note, was, now, to, names, given, but=()):
    """Where what hangs on a medication goes as an import is undone, {table: {id: (from, to, whether it's back)}}: to the medication it was set on (_place,
    by was.sets; names: its), else, where no note says, back the way it came (by the import's note and the renames there still are: none in but), as far
    as a medication there is then (now: _State then, its rows as they are till they go home). What's been set on it since goes with the medication's newest
    record (to: {its key: medication}), also where the one left with its name is hidden. Where neither
    is there, it goes to the one whose records came in under one of those names. What a rename of the person's took along only
    as the import had made two medications one goes back to its own. was: _State before the undo; given: _own_names'."""
    from . import medications
    there, hidden = set(now.by), {k for k, m in now.by.items() if m.get("hidden")}
    unread, came = _unread(db, was.sets.values(), names, now.lost), (now.newest, now.came)
    ways = collections.defaultdict(list)   # {(table, id): [(from, to, whose rename)]}
    for v in [None, *(v for i, v in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action='rename'", (pid,)) if i not in but)]:
        v = v and readable(lambda v=v: records._dec(v))
        whose = readable(lambda v=v: medications.med_key(v["was"]["title"])) if v else None
        took = _ways([v]) if v else note["moved"]
        if v and but:
            _came_from(took, note["moved"])   # (as take_back does)
        for t, x in took.items():
            for i, way in x.items():
                ways[t, i].append((*way, whose))
    hung, out = {t: set(ids) for t, ids in (note["hung"] or {}).items()}, {}
    for (t, i), r in now.rows.items():
        at = r["at"]
        if of := was.sets.get((t, i)):
            m = _place(r["key"], of, {**names, **was.joined(r["key"], now.where)}, there, hidden, given, lambda: came, unread)
            if m and m["key"] != r["key"]:
                named = next((a for a, *_ in ways.get((t, i), ()) if _key(t, a) == m["key"]), m["name"])   # (as it was worded)
                out.setdefault(t, {})[i] = (at, named if t == "journal" else m["key"], True)
            if m:
                continue
        first, hangs = note["moved"].get(t, {}).get(i), i in hung.get(t, ())
        own = next((o for a, to_, whose in ways.get((t, i), ()) if whose and to_ == at and (o := first[0] if first and a in first else a if hangs else None)
                    and whose != _key(t, o) in there), None)
        if own is not None:
            out.setdefault(t, {})[i] = (at, own, True)
            continue
        if not first and not hangs and _key(t, at) in hidden and (m := to.get(_key(t, at))) and m["key"] != _key(t, at):
            out.setdefault(t, {})[i] = (at, m["name"] if t == "journal" else m["key"], False)
            continue
        if _key(t, at) in there and not (first and first[1] == at and _key(t, first[0]) in there) or not first and _key(t, at) not in was.by:
            continue
        home, seen = at, []
        while home is not None and (home == at or _key(t, home) not in there):
            seen.append(home)
            home = next((a for a, to_, _ in ways.get((t, i), ()) if to_ == home and a not in seen), None)
        returns = home is not None
        if home is None and not hangs and (m := to.get(_key(t, at))):
            home = m["name"] if t == "journal" else m["key"]
            if m["key"] not in there:
                seen, home = [*seen, home], None
        if home is None:
            if m := next((came[0][k] for x in reversed(seen) if (k := _key(t, x)) in came[0]), None):
                home = m["name"] if t == "journal" else m["key"]
        if home is not None:
            out.setdefault(t, {})[i] = (at, home, returns)
    for t in {"med_entries", "med_supply"} & out.keys():   # (a medication keeps one of each: one there already stays, medications._plan)
        there = [({"id": i}, {"at": r["at"]}) for (t_, i), r in sorted(now.rows.items()) if t_ == t]
        fit = {r["id"] for r, *_ in medications._plan(there, "at", {i: home for i, (at, home, _) in out[t].items() if at != home})}
        out[t] = {i: x for i, x in out[t].items() if i in fit}
    return out


def _ids(sets):
    """The ids of the records in sets ({..: _set_on's})."""
    return {x for of in sets.values() for x in of[2:] if isinstance(x, int) and 0 < abs(x) < 2 ** 63}


def _keep_on(db, pid, was, names, here, lost, homes):
    """Once an import is undone: the notes of those still here say what each row was set on (was.sets), for their own undo; by its name for a
    record that's gone (0 where that can't be read). names: _homes'; here: the records there are; lost: those in doubt (in_doubt); homes: _homes'."""
    others = _others(db, pid, None)
    if not others:
        return
    for other in others.values():
        other["of"] = other["of"] or {}
    said, new = {}, collections.defaultdict(dict)
    there = {i for ch in records._chunks(list(_ids(was.sets)))   # (those joined into another too)
             for (i,) in db.execute(f"SELECT id FROM events WHERE id IN ({','.join('?' * len(ch))})", ch)}
    gone = _unread(db, was.sets.values(), names, lost) - set(lost)
    for (t, i), of in was.sets.items():
        if of:
            key = _key(t, homes[t][i][1]) if i in homes.get(t, {}) else was.rows[t, i]["key"] if (t, i) in was.rows else None   # (where it is by now)
            its = {**names, **(joined := was.joined(key, here))}
            of = said.setdefault((tuple(of), *joined), [*of[:2], *dict.fromkeys(0 if x in gone else x if x in here or x in there or x in lost or isinstance(x, str) else its[x]["name"]
                                                                     for x in of[2:] if x in names or x in lost or x in gone or isinstance(x, str))])
        new[t][i] = of if len(of) > 2 else []
    for n, (k, other) in enumerate(reversed(others.items())):   # (what none of them had goes in the last)
        mine = {t: {i: of for i, of in x.items() if i in other["of"].get(t, {}) or n == 0 and not any(i in o["of"].get(t, {}) for o in others.values())} for t, x in new.items()}
        if mine != other["of"]:
            other["of"] = mine
            _note(db, k, other)


def _came_as(db, now, bodies=None, more=()):
    """({key of the name a record came in under: the medication the newest of those is in now}, {record's id: that key}, {record's id: that name}) (now:
    _where's; bodies: {id: its body} of those that will have another; more: ids of others here, for the last two)."""
    from . import medications
    out, titles = {}, {}
    for ch in records._chunks([*now, *(i for i in more if i not in now)]):
        for i, body in db.execute(f"SELECT id, body FROM events WHERE id IN ({','.join('?' * len(ch))})", ch):
            b = (bodies or {}).get(i) or (records._dec(body) if i in now else readable(lambda body=body: {**records._dec(body)}) or {})
            if not b:   # (one that's joined into another, and damaged)
                continue
            titles[i] = str(b.get("title") or "")
            out.setdefault(medications.med_key(b.get("title")), []).append((str(b.get("t")), i))
    return {k: now[max(here)[1]] for k, xs in out.items() if (here := [x for x in xs if x[1] in now])}, {i: k for k, xs in out.items() for _, i in xs}, titles


def medicines(db, pid, lost=None):
    """The profile's medications, the hidden among them. lost: whole()'s."""
    from . import medications
    return medications.whole(db, pid, lost=lost)[0]


def named_since(db, pid, was):
    """{key of a medication there was (hanging()'s): the medication its newest record is in now}."""
    return _newest_in(was.meds, _where(readable(lambda: medicines(db, pid)) or ()))


def _newest_in(had, where):
    from . import medications
    return {m["key"]: where[i] for m in had if (i := medications._newest(m)) in where}


def _where(meds):
    """{a record's id: the one of these medications it's of}."""
    return {i: m for m in meds for i in [i for sp in m.get("spans") or [] for i in sp.get("ids") or []] + [f["id"] for f in m.get("fills") or []]}


def settle(db, pid, iid, note, was, mid, but=()):
    """Once import iid is undone (note: noted()'s; was: hanging()'s before it; mid: where each of its medications was before the import's records went,
    _newest_in's): what hangs on a medication that lost its name goes to the one it's in now (_homes). -> what's to be said (phone_lines.told): what's left of the
    schedule and the logged doses of one that isn't there any more, by its name, too."""
    from . import medications
    lost, memory = set(), {}
    meds, rows = readable(lambda: medicines(db, pid, lost)), _hanging(_rows_kept(db, pid))
    if meds is None:
        medications.back(db, pid, {k: [[i, *way] for i, way in note["moved"].get(t, {}).items()] for k, t in MOVED.items()})
        return []
    now = _State(db, meds, lost, rows, more=_ids(was.sets))
    names, homes = _home(db, pid, note, was, now, mid)
    if but is None:   # (what it doesn't change it doesn't move either, as nothing's said of that: _Plan.renames)
        homes = {}
    medications.back(db, pid, {k: [[i, home, at] for i, (at, home, _) in homes.get(t, {}).items()] for k, t in MOVED.items()})
    _hand_on(db, pid, homes)
    _keep_on(db, pid, was, names, now.where, lost, homes)
    for i, ids, left in note["stopped"]:
        memory.setdefault(i, []).append((ids, left))
    return phone_lines.told(db, pid, was, "undo", memory, note["named"], but=but)[0] if but is not None else []


def _home(db, pid, note, was, now, mid, but=(), others=None):
    """({record's id: the medication it's of, by the name it came in under where it's gone}, _homes') as an import is undone."""
    names = {**{i: {"key": k, "name": was.titles[i]} for i, k in was.came.items()}, **now.where}
    to = {k: now.by.get(m["key"], m) for k, m in {**mid, **_newest_in(was.meds, now.where)}.items()}
    if not (any(note["brought"].get(t) for t in ("med_entries", "edits")) or note["hung"] is not None or was.where.keys() - now.where.keys()
            or any(now.came.get(i, k) != k for i, k in was.came.items())):   # (else it changed none)
        return names, {}
    return names, _homes(db, pid, note, was, now, to, names, _own_names(db, pid, [note, *(_others(db, pid, None) if others is None else others).values()]), but)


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


def still(moved, was, after):
    """Of what a rename took along (edits.moved), as the person takes it back: what came from a medication there is, but for what was set only on
    records that are in the medication it's under (was: hanging()'s; after: the medications now). The rest, set under a name an import gave and
    that's gone since, goes with the medication (medications.follow)."""
    where = _where(after)

    def stays(t, i):
        ids, r = [x for x in (was.sets.get((t, i)) or ())[2:] if x], was.rows.get((t, i))
        return bool(ids) and r is not None and all(x in where and where[x]["key"] == r["key"] for x in ids)
    there = {m["key"] for m in after}
    return {k: [x for x in xs if _key(MOVED[k], x[1]) in there and not stays(MOVED[k], x[0])] for k, xs in (moved or {}).items() if k in MOVED}


def _shown(db, pid):
    """(medications.whole's, medications.kept's); of the records that can be read, once for a connection, where they
    can't all be: what's damaged of one import says nothing about another."""
    from . import medications

    def ask(db):
        return records.made(db, pid, "medications to undo", None, lambda page, ids: medications._whole(db, pid)) or ((), (), {}), \
            records.made(db, pid, "medications as they came in", None, lambda page, ids: medications.kept(db, pid)) or medications.kept(db, pid)
    try:
        return ask(db)
    except BROKEN:
        from . import phone_damage
        key = (pid, *db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone())
        if getattr(db, "rest", (None,))[0] != key:
            with phone_damage.readable(db, pid) as (rest, _):
                got = ask(rest)
                db.rest = key, (got[0], (*got[1][:3], unsure(db, rest, pid)))
        return db.rest[1]


def _put_back(db, iid):
    """{a record's id: what it was} of those that import iid changed in place and its undo puts back: none that a later import has changed since
    (sync._unapply)."""
    return {i: records._dec(was) for i, was in db.execute("""SELECT event_id, previous FROM sync_changes c WHERE import_id=? AND event_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM sync_changes x WHERE x.event_id=c.event_id AND x.id>c.id)""", (iid,))}


def _with(raw, back):
    """medications.raw's with these records as they were (back: _put_back's)."""
    from . import medications
    events, details = {e["id"]: e for e in raw["events"]}, {**raw["details"]}
    for i, was in back.items():
        if i in events or was["body"].get("k") in medications.MED_KINDS:
            events[i] = {"id": i, **was["body"], "imp": events.get(i, {}).get("imp")}
            details.pop(str(i), None)
            details.update({str(i): was["detail"]} if was["detail"] is not None else {})
    return {"events": sorted(events.values(), key=lambda e: (str(e.get("t") or ""), e["id"])), "details": details}


def _go_back(rows, moved):
    """rows (_hanging's) as medications.back leaves them of what moved. -> {(table, id): what each that goes is kept by then}"""
    from . import medications
    out = {}
    for k, t in MOVED.items():
        want = {i: frm for i, frm, to in medications.sound(moved).get(k, ()) if (t, i) in rows and rows[t, i]["at"] == to != frm}
        if t in ("med_entries", "med_supply"):   # (one of each)
            want = {r["id"]: frm for r, *_, frm in medications._plan([({"id": i}, {"at": r["at"]}) for (t_, i), r in sorted(rows.items()) if t_ == t], "at", want)}
        out.update({(t, i): frm for i, frm in want.items()})
    for (t, i), frm in out.items():
        rows[t, i].update(at=frm, key=_key(t, frm))
    return out


def _then(db, pid, iid, plan):
    """What phone_lines.told() is to say of an import that isn't undone yet."""
    from . import medications
    if not plan.renames():
        return []
    back = [(t, row, i) for t, row, i in plan.back if t in BY_MED or t == "edits"]
    kept = {t: {i: r for i, r in x.items() if i not in plan.gone.get(t, {})} for t, x in _rows_kept(db, pid).items()}
    for t, row, i in back:
        if t in BY_MED:
            kept[t].pop(i, None)
            kept[t][row["id"] if row.get("id") not in kept[t] else i] = row
    if not any(kept.values()) and not any(plan.gone.get(t) for t in BY_MED):
        return []
    records_ = {i for i, b in db.execute("SELECT id, body FROM events WHERE import_id=?", (iid,)) if readable(lambda b=b: records._dec(b).get("k")) in medications.MED_KINDS}

    def then():
        (had, fixes, hides), given = _shown(db, pid)
        doubted = in_doubt(given[3])
        others = _others(db, pid, None)
        sets, now_kept = _known(db, pid, others, given), _rows_kept(db, pid)
        for t, x in _still_unsaid(others, sets, now_kept, had, hides, doubted).items():
            sets.update({(t, i): of for i, of in x.items()})
        was = _State(db, had, doubted, _hanging(now_kept), sets, _mine(fixes, others), called=_called(db, pid) if doubted else ())
        gone = {t: {*plan.gone.get(t, {}), *(i for t_, _, i in back if t_ == t)} for t in ("edits", "med_entries")}
        back_ = _put_back(db, iid)   # (it's undone in this order: history.undo)
        came, bodies = _with(given[0], back_), {i: x["body"] for i, x in back_.items()}
        rows_ = [*given[1], *({**row, "id": -n, "username": None} for n, (t, row, _) in enumerate(back, 1) if t == "edits")]
        entries = [*(x for x in given[2] if x["id"] not in gone["med_entries"]), *({"id": row["id"], **records._dec(row["body"])} for t, row, _ in back if t == "med_entries")]
        hung = _hanging(kept)
        for x in back_.values():
            went = _go_back(hung, x.get("moved"))
            entries = [{**e, "key": went.get(("med_entries", e["id"]), e["key"])} for e in entries]
        mid = medications.whole(db, pid, gone["edits"], (came, rows_, entries, given[3]))[0]   # without the names it gives
        raw = {**came, "events": [e for e in came["events"] if e["id"] not in records_]}
        its = {i for (i,) in db.execute("SELECT id FROM events WHERE import_id=?", (iid,))}
        blur = {k: left for k, x in given[3].items() if (left := x - its - (set() if k else back_.keys())) or not x}   # (what of the import can't be read goes as well)
        blur = {k: x for k, x in blur.items() if not isinstance(k, tuple) or k[0] is not None}
        if None in blur:   # (nothing will tell a join into one that went with the import from one into what can't be read)
            joins = [r for r in db.execute("SELECT id, target, other FROM edits WHERE profile_id=? AND action='merge'", (pid,)) if r["id"] not in gone["edits"]]
            joins += [{**row, "id": -n} for n, (t, row, _) in enumerate(back, 1) if t == "edits" and row["action"] == "merge"]
            blur.update(_joined_unread(joins, [e for e in came["events"] if e["id"] not in its]))
        lost = set()
        meds = medications.whole(db, pid, gone["edits"], (raw, rows_, entries, blur), lost)[0]
        now = _State(db, meds, lost, hung, bodies=bodies, more=_ids(sets) - its)
        _, homes = _home(db, pid, plan.note, was, now, _newest_in(had, _where(mid)), gone["edits"], plan.others)
        for t, x in homes.items():
            for i, (_, home, _) in x.items():
                now.rows[t, i].update(at=home, key=_key(t, home))
        if to := {i: home for i, (_, home, _) in homes.get("med_entries", {}).items()}:   # (a change of a medication ends or hides the one it's of by then)
            entries = [{**x, "key": to.get(x["id"], x["key"])} for x in entries]
            now = _State(db, medications.whole(db, pid, gone["edits"], (raw, rows_, entries, blur))[0], lost, now.rows, bodies=bodies, more=_ids(sets) - its)
        if doubted:
            now.called = _called(db, pid, gone["edits"], [row for t, row, _ in back if t == "edits"])
        memory = {}
        for i, ids, left in plan.note["stopped"]:
            memory.setdefault(i, []).append((ids, left))
        return phone_lines.compared(db, was, now, "undo", memory, plan.note["named"], will=True, but=plan.bared)[0]
    return readable(then) or []
