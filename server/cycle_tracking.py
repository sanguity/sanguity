"""Menstrual cycle tracking in the app (#183): the setting that turns it on for a profile, what the watch receiver is
told, and what the page reads. server/cycle.py has the records themselves and the privacy rules; server/routes_cycle.py
the routes.

The setting is a settings-table row, key "_cycle" (profile scope, sealed with crypto.enc like any private setting, so
it goes with the profile when it's deleted; not in the settings registry, so it's never in the merged settings, an
export or a reset): {"on", "since", "changed", "by", "purge", "purge_at", "purge_upto"} (the latest
deletion asked: its token, when, and the highest upload, import and job ids it covers). Off is the default: no row.
Turned off, the row stays only until the receiver says it has done the deletion that asks for, then goes (forget_done,
#935: the page's status read and each start). Only the profile's owners change it; its owners and editors see the records;
viewers neither, and the page doesn't tell them it exists.

The app never keeps the records. The receiver keeps them (in its sealed database and archive) for a profile it's told
has tracking on, and writes them to cycle.json beside the profile's daily.json; the app reads that file when a page
asks (read()). watch_keys.publish() tells the receiver, in its secrets file, which profiles' slots have tracking on
("cycle") and the latest deletion each asked for ("cycle_purge": a new random token each time). Turning tracking
off asks for a deletion too. The receiver deletes the records from its database and rewrites every archived upload
without them, then says which deletion it did in cycle.json ("purged"), which status() shows. Until then nothing is
shown: a deletion asked for hides the records at once, whatever the receiver has done.

Uploaded Apple Health exports (#223): an export's cycle records are read only for a profile with tracking on
(jobs.py asks the importer for them then, and only then), and kept as the import's own, sealed, apart from its watch
summary: <profile_dir>/watch/cycle/<import id>.json, a list of records in cycle.json's shape (from Health Auto Export,
app "Apple Health", so a record both sent is shown once). They are never in daily.json. The page gets them with the
receiver's (status()); undoing the import takes them away (watch_store.forget_import); turning tracking off, or
asking for everything to be deleted, deletes them all at once, here in the app (drop_imported), and an import still
waiting for review that held nothing else is cancelled, and its upload with it (#539). The uploaded export itself is
written again without them then (#555: it kept them until its review was cancelled or its import undone), as the
receiver rewrites its archived uploads, and as it's uploaded while tracking is off (strip_uploads): an upload holds
cycle records only while tracking is on, and sexual activity never. One an older version kept as it came, or a backup
made by one brings back, is written so once at start-up (strip_old).
"""
import errno, itertools, json, os, pathlib, secrets, shutil, sqlite3

from . import config, crypto, cycle, db as dbm, uploads

KEY = "_cycle"


class Unreadable(crypto.KeyError_):
    """(setting) A profile's setting is there and can't be read: not known on or off, so never taken as off (what's kept
    while it's on would be deleted) nor written over. A request is answered so in words (main.cycle_unreadable)."""


NOT_HERE = "The cycle records aren't available to you here."
UNREAD = (ValueError, TypeError, AttributeError, crypto.KeyError_)


def _too_deep():
    """What a value nested too deep raises, passed over as one of UNREAD on a phone alone: a server's stops what reads it."""
    return (RecursionError,) if config.PHONE else ()


def setting(db, pid):
    r = db.execute("SELECT sealed FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid)).fetchone()
    if r is None:
        return {}
    try:
        return dict(json.loads(crypto.dec(r["sealed"])).items())
    except UNREAD + _too_deep():
        raise Unreadable("A cycle tracking setting can't be read.") from None


def unreadable(db, pid):
    try:
        setting(db, pid)
        return False
    except Unreadable:
        return True


def _opens(v, read):
    if v and len(v) > NOTE_MOST:   # never parsed
        return False
    try:
        read(json.loads(crypto.dec(v)))
        return True
    except UNREAD + (RecursionError,):
        return False


def is_on(db, pid):
    return bool(setting(db, pid).get("on"))


def mark(db, pid):
    """How tracking stands: (on, the latest deletion asked for, when it was last turned). Turning it off or deleting
    changes it (#539: an export read meanwhile leaves out what it read, jobs._import), and so does turning it on again
    after the row went (forget_done)."""
    v = setting(db, pid)
    return bool(v.get("on")), v.get("purge"), v.get("changed")


def changed_by(db, pid):
    """The account that last changed the setting ({"id", "username"}), or None (removed since)."""
    return db.execute("SELECT u.id, u.username FROM settings s JOIN users u ON u.id=s.changed_by WHERE s.key=? "
                      "AND s.profile_id=? AND s.user_id IS NULL", (KEY, pid)).fetchone()


def _store(db, pid, v, by):
    db.execute("""INSERT INTO settings(key, profile_id, user_id, value, sealed, changed, changed_by) VALUES(?, ?, NULL, NULL, ?, ?, ?)
                  ON CONFLICT(key, IFNULL(profile_id, 0), IFNULL(user_id, 0))
                  DO UPDATE SET sealed=excluded.sealed, changed=excluded.changed, changed_by=excluded.changed_by""",
               (KEY, pid, crypto.enc(json.dumps(v, separators=(",", ":"))), dbm.now(), by))


def turn(db, pid, on, by):
    """Turn tracking on or off (inside the caller's transaction; publish after it commits). Off asks the receiver to
    delete everything it keeps, and the caller deletes what uploads brought once it commits (drop_imported). Returns
    whether anything changed."""
    v = setting(db, pid)
    if bool(v.get("on")) == bool(on):
        return False
    v.update(on=bool(on), changed=dbm.now(), by=by)
    if on:
        v["since"] = dbm.now()
    else:
        v.pop("since", None)
        v.update(purge=secrets.token_hex(12), purge_at=dbm.now(), purge_upto=_limits(db, pid))
        _owe(db, pid)
    _store(db, pid, v, by)
    return True


def delete_all(db, pid, by):
    """Ask for everything kept to be deleted, leaving tracking as it is (inside the caller's transaction; then
    drop_imported once it commits)."""
    v = setting(db, pid)
    v.update(purge=secrets.token_hex(12), purge_at=dbm.now(), purge_upto=_limits(db, pid))
    _owe(db, pid)
    _store(db, pid, v, by)


OWED = "cycle_owed"   # meta, sealed: the profiles whose deletion the app hasn't done its own part of yet (#1205)


def _owed(db):
    """{profile id: (the highest upload, import and job ids it had when its deletion was asked, or None: all)}."""
    v = dbm.meta_get(db, OWED)
    try:
        return _owed_in(json.loads(crypto.dec(v))) if v else {}
    except UNREAD + (RecursionError,):
        return {}


def _owed_in(got):
    if isinstance(got, list):   # (as the first of #1205 kept it: the profiles alone)
        return {int(p): None for p in got}
    return {int(p): (tuple(int(x) for x in lim) if lim is not None else None) for p, lim in got.items()}


def _set_owed(db, owed):
    if not _reads(db, OWED):
        _ask_again(db)
        owed = {**_owed(db), **owed}
    _set_note(db, OWED, {str(p): (list(lim) if lim else None) for p, lim in sorted(owed.items())})


def _set_note(db, name, v):
    """Write (or with nothing in it, remove) the sealed note name. One there that can't be read is set aside first, never
    written over (reread_notes)."""
    if not _reads(db, name):
        dbm.meta_set(db, name + ASIDE, json.dumps(_aside(db, name) + [dbm.meta_get(db, name)]))
    dbm.meta_set(db, name, crypto.enc(json.dumps(v, sort_keys=True)) if v else None)


NOTE_MOST = 1 << 20   # bytes of a note or of its set-aside values, at most what is parsed: far more than one ever holds
ASIDE = "_unread"   # meta, after a note's name: that note's values that couldn't be read when a new one was written, sealed


def _reads(db, name):
    v = dbm.meta_get(db, name)
    return not v or _opens(v, _NOTES[name])


def _aside(db, name):
    v = dbm.meta_get(db, name + ASIDE)
    if v and len(v) > NOTE_MOST:
        return [v]
    try:
        return [str(x) for x in json.loads(v)] if v else []
    except (ValueError, TypeError, RecursionError):   # (damaged itself, or nested too deep: kept as one more)
        return [v]


def _ask_again(db):
    """What deletions still owe can't be read (OWED, or RESTORED): every deletion asked, as the profiles' settings say, is
    owed again (_asked), and the note set aside, so none is said to be done before it is. A profile whose setting can't
    be read either waits in RESTORED until it can. RESTORED may have named one with tracking off whose row is gone
    (forget_done): each profile with it off is owed too."""
    if _reads(db, OWED) and _reads(db, RESTORED):
        return
    again, wait = {}, _brought_back(db)
    for (pid,) in db.execute("SELECT profile_id FROM settings WHERE key=? AND user_id IS NULL AND profile_id IS NOT NULL", (KEY,)).fetchall():
        if unreadable(db, pid):
            wait.add(pid)
        elif setting(db, pid).get("purge"):
            again[pid] = _asked(db, pid)
    if not _reads(db, RESTORED):
        for (pid,) in db.execute("SELECT id FROM profiles").fetchall():
            if pid not in again and not unreadable(db, pid) and not is_on(db, pid):
                again[pid] = _limits(db, pid)
    owed = _owed(db)
    if not _reads(db, OWED):
        _set_note(db, OWED, None)
    _set_note(db, RESTORED, sorted(wait))
    _set_owed(db, {**owed, **again})


def _asked(db, pid):
    """The highest upload, import and job ids a deletion covers that is worked out later than it was asked: with tracking
    off, all; on, those made before the latest was asked or tracking was turned on, whatever came since kept."""
    v = setting(db, pid)
    if not v.get("on"):
        return _limits(db, pid)
    then = max([t for t in (v.get("since"), v.get("purge_at")) if isinstance(t, int)], default=0)
    return tuple(db.execute(f"SELECT COALESCE(MAX(id), 0) FROM {t} WHERE profile_id=? AND {at}<=?", (pid, then)).fetchone()[0]
                 for t, at in (("uploads", "created"), ("imports", "at"), ("jobs", "created")))


def reread_notes(db):
    """(atrest.seal_everything) What _set_note set aside that can be read by now (its key put back) goes in its note
    again, beside what that says since: a deletion done again meanwhile is done once more, up to the same ids."""
    for name, read in _NOTES.items():
        back = [v for v in _aside(db, name) if _opens(v, read)]
        if not back or not (_reads(db, name) and _reads(db, RESTORED)):
            continue
        with dbm.transaction(db):
            got = [read(json.loads(crypto.dec(v))) for v in back]
            if name == RESTORED:
                _set_note(db, name, sorted(_brought_back(db).union(*got)))
            else:
                old = {k: x for g in got for k, x in g.items()}
                if name == OWED:   # (None, all there was then: worked out as a restore's is)
                    _set_note(db, RESTORED, sorted(_brought_back(db) | {p for p, lim in old.items() if lim is None}))
                    _set_owed(db, {**{p: lim for p, lim in old.items() if lim is not None}, **_owed(db)})
                else:
                    _set_refusals(db, {**old, **_refusals(db)})
            kept = [v for v in _aside(db, name) if v not in back]
            dbm.meta_set(db, name + ASIDE, json.dumps(kept) if kept else None)


def _unread(db):
    """Each value of the notes that can't be read, and the profiles whose setting can't: a label for each."""
    pids = db.execute("SELECT profile_id FROM settings WHERE key=? AND user_id IS NULL AND profile_id IS NOT NULL", (KEY,)).fetchall()
    return [f"{name} {n}" for name, read in _NOTES.items() for n, v in enumerate([dbm.meta_get(db, name)] + _aside(db, name))
            if v and not _opens(v, read)] + [f"setting {p}" for (p,) in pids if unreadable(db, p)]


def _pids(got):
    return {int(p) for p in got}


def _brought_back(db):
    """RESTORED's profiles; none where it can't be read."""
    v = dbm.meta_get(db, RESTORED)
    return _pids(json.loads(crypto.dec(v))) if v and _reads(db, RESTORED) else set()


def _limits(db, pid):
    """The highest upload, import and job ids a profile has (0: none): what a deletion asked now covers (#1205)."""
    return tuple(db.execute(f"SELECT COALESCE(MAX(id), 0) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0]
                 for t in ("uploads", "imports", "jobs"))


def _owe(db, pid):
    """(#1205) A deletion asked for (tracking turned off, everything deleted, or a restore's, restored): the app owes its
    own part of it, drop_imported, which rewrites every uploaded Apple Health export, often gigabytes. Noted, sealed
    (nothing plain may say which profiles track their cycle, #935), in the transaction that asks for it, with the
    highest upload, import and job ids there are then, and taken off only once drop_imported has done all of it: a stop
    part-way, or a rewrite that fails (no room for the copy), leaves it, and each start does it again (restored), up to
    those ids only, so what's uploaded and imported after it was asked (tracking on again) isn't deleted with it. Until
    then the deletion isn't done (status), and its row stays."""
    _set_owed(db, {**_owed(db), int(pid): _limits(db, pid)})


def covers(db, pid, jid):
    """(jobs, as a review is saved) Whether a deletion covers job jid, so what it holds isn't kept: one still owed, or the
    latest asked, done or not (its job ids in the setting, "purge_upto": a review being saved is confirmed no more, so
    the deletion is done before it's saved; OWED may not be readable either). A setting without them, an older
    version's: a job made by when it was asked."""
    owed = _owed(db)
    if int(pid) in owed and (owed[int(pid)] is None or jid <= owed[int(pid)][2]):
        return True
    v = setting(db, pid)
    if not v.get("purge"):
        return False
    upto, at = v.get("purge_upto"), v.get("purge_at")
    if isinstance(upto, list) and len(upto) == 3 and isinstance(upto[2], int):
        return jid <= upto[2]
    return isinstance(at, int) and bool(db.execute("SELECT 1 FROM jobs WHERE id=? AND created<=?", (jid, at)).fetchone())


def _paid(db, pid, lim):
    """(drop_imported) The profile's part owed taken off, unless a deletion asked since (other ids) owes more."""
    with dbm.transaction(db):
        owed = _owed(db)
        if int(pid) in owed and owed[int(pid)] == lim:
            del owed[int(pid)]
            _set_owed(db, owed)


def owed(db, pid):
    """Whether the app owes the profile's deletion its own part; so too any deletion asked while what is owed can't be
    read (until _ask_again), or a restore's part isn't worked out yet."""
    return int(pid) in _owed(db) or int(pid) in _brought_back(db) or \
        not (_reads(db, OWED) and _reads(db, RESTORED)) and bool(setting(db, pid).get("purge"))


def forget_done(db, pid=None):
    """Tracking off and the deletion it asked for done (the receiver says so in cycle.json): the setting's row goes
    (#935), so nothing the app keeps, its backups included, says the profile ever tracked its cycle. Until then the row
    holds the deletion the receiver is asked for, and what it covers (covers: asked as a review is saved, so it stays
    while one is). Asked again under the write lock as it goes, so tracking turned on meanwhile keeps it. pid None:
    every profile's (at start-up). Returns how many went; the caller publishes after (the receiver has nothing more to
    do for it). Not inside a transaction: it takes its own."""
    q = "SELECT profile_id AS pid FROM settings WHERE key=? AND user_id IS NULL AND profile_id IS NOT NULL"
    rows = db.execute(q + ("" if pid is None else " AND profile_id=?"), (KEY,) + (() if pid is None else (pid,))).fetchall()
    gone = 0
    for r in rows:
        if not _forgettable(db, r["pid"]):   # (first without the lock: the page asks this at each read)
            continue
        with dbm.transaction(db):
            if _forgettable(db, r["pid"]):
                gone += db.execute("DELETE FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, r["pid"])).rowcount
    return gone


def _forgettable(db, pid):
    """(forget_done) Whether the profile's setting can go: off, its deletion done, the app's part and the receiver's."""
    if unreadable(db, pid):   # (not known off)
        return False
    v = setting(db, pid)
    if v.get("on") or (v.get("purge") and (read(db, pid) or {}).get("purged") != v["purge"]) or owed(db, pid):
        return False
    # (a review being saved asks it what the deletion covers, tracking on again by then or not)
    return not db.execute("SELECT 1 FROM jobs WHERE profile_id=? AND state IN ('queued', 'running') AND stage='saving'", (pid,)).fetchone()


def keys_doc(db):
    """What the receiver's secrets file says about cycle tracking: {"cycle": [slots with it on], "cycle_purge":
    {slot: the latest deletion asked for}}. A profile whose setting can't be read stays as the file last said (_told):
    named off, the receiver would delete its records."""
    from . import watch_keys
    on, purge = [], {}
    for r in db.execute("SELECT s.profile_id AS pid FROM settings s JOIN profiles p ON p.id=s.profile_id "
                        "WHERE s.key=? AND s.user_id IS NULL ORDER BY s.profile_id", (KEY,)).fetchall():
        slot = watch_keys._slot_for(db, r["pid"])
        v = _told(slot) if unreadable(db, r["pid"]) else setting(db, r["pid"])
        if v.get("on"):
            on.append(slot)
        if v.get("purge"):
            purge[slot] = v["purge"]
    return {"cycle": on, "cycle_purge": purge}


def _told(slot):
    """(keys_doc) A slot's {"on", "purge"} as the receiver's secrets file has them now; on where that can't be read
    either: what the receiver keeps too long, a readable setting deletes yet, and what it deletes is gone."""
    try:
        doc = json.loads(crypto.read_file(config.WATCH_KEYS))
        return {"on": slot in doc["cycle"], "purge": doc["cycle_purge"].get(slot)}
    except UNREAD + (OSError, KeyError) + _too_deep():
        return {"on": True}


def path(db, pid):
    """Where the receiver writes this profile's cycle.json: beside its daily.json."""
    from . import watch_keys
    return os.path.join(os.path.dirname(watch_keys.summary_path(watch_keys._slot_for(db, pid))), "cycle.json")


def read(db, pid):
    p = path(db, pid)
    try:
        v = json.loads(crypto.read_file(p)) if os.path.isfile(p) else None
    except (OSError, ValueError, crypto.KeyError_):
        return None
    return v if isinstance(v, dict) else None


def status(db, pid, role):
    """What the page is given (owners and editors only): whether tracking is on and who may change it, the latest
    deletion and whether the receiver has done it, and, while on, the spans and marks to show."""
    from . import watch_keys
    v, doc = setting(db, pid), read(db, pid) or {}
    on, token, left = bool(v.get("on")), v.get("purge"), owed(db, pid)
    pending = bool(token) and (doc.get("purged") != token or left)   # the receiver's part, and the app's own (#1205)
    out = {"on": on, "can_change": role == "owner", "since": v.get("since") if on else None, "ready": watch_keys.ready(),
           "deletion": {"asked": v.get("purge_at"), "done": None if pending else doc.get("purged_at"), "uploads_left": left,
                        "unlisted": left and _unlisted(db, pid)} if token else None,
           "spans": [], "marks": [], "count": 0, "updated": None}
    recs = (doc.get("records") if doc.get("on") and isinstance(doc.get("records"), list) else []) + imported(db, pid)   # (#223)
    if on and not pending and recs:
        v = cycle.view(recs)
        out.update(spans=[{**s, **dict(zip(("title", "text"), cycle.words(s)))} for s in v["spans"]],
                   marks=[{**m, "title": cycle.mark_words(m)} for m in v["marks"]], count=len(recs), updated=doc.get("updated"))
    return out


def _unlisted(db, pid):
    """(status) Whether the deletion owed waits for an upload whose list of files can't be read: done once it's removed."""
    upto = (_owed(db).get(int(pid)) or (None,))[0]
    for (uid,) in db.execute("SELECT id FROM uploads WHERE profile_id=? AND state='ready'" + ("" if upto is None else " AND id<=?"),
                             (pid,) + (() if upto is None else (upto,))).fetchall():
        try:
            uploads.manifest(db, pid, uid)
        except UNREAD + (KeyError,) + _too_deep():
            return True
    return False


# ---- cycle records an uploaded Apple Health export brought (#223)
def imported_dir(pid):
    from . import profiles as prof
    return os.path.join(prof.profile_dir(pid), "watch", "cycle")


def imported_path(pid, import_id):
    return os.path.join(imported_dir(pid), f"{int(import_id)}.json")


def save_imported(db, pid, import_id, recs):
    """Keep an import's cycle records as its own (inside the import's transaction), only while tracking is on and
    only for an import that can be undone. Returns how many were kept."""
    recs = [r for r in recs or [] if isinstance(r, dict) and r.get("kind") in cycle.LABEL]
    if import_id is not None and os.path.isfile(imported_path(pid, import_id)):   # left by a save that rolled back
        os.remove(imported_path(pid, import_id))
    if not recs or import_id is None or not is_on(db, pid):
        return 0
    os.makedirs(imported_dir(pid), exist_ok=True)
    crypto.write_file(imported_path(pid, import_id), json.dumps(recs, separators=(",", ":")).encode())
    return len(recs)


def imported(db, pid):
    """The cycle records of the profile's imports that still exist, oldest import first; [] while tracking is off."""
    d = imported_dir(pid)
    from . import watch_store
    ids = sorted(int(n[:-5]) for n in watch_store._listed(d) if n.endswith(".json") and n[:-5].isdecimal()) if os.path.isdir(d) else []
    if not ids or not is_on(db, pid):
        return []
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND id IN (SELECT value FROM json_each(?))",
                                     (pid, json.dumps(ids)))}
    out = []
    for i in ids:
        if i in live:
            try:
                v = json.loads(crypto.read_file(imported_path(pid, i)))
            except (OSError, ValueError, crypto.KeyError_) + _too_deep():
                continue
            out += [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []
    return out


def strip_uploads(db, pid, upload_id=None, on=False, upto=None, skip=()):
    """Write a profile's uploaded Apple Health exports again without what isn't kept (#555): sexual activity always,
    and while tracking is off (on False) every cycle record, basal body temperature and the other reproductive
    records (#1239.5), as the receiver leaves them out of a phone's upload (cycle.strip): each Apple Health export
    among its ready uploads (or upload_id's alone), whatever its .xml file is called (#1205, as
    apple_health._export_file reads it: <HealthData in its head), streamed, the rest of it as it was. Called when tracking is turned off or everything deleted (drop_imported), and as an upload is
    finished (routes_uploads.py, export.py), so an upload holds none while it's off. One that can't be read (not
    well-formed, entities) is left as it came: its import refuses it, and the upload goes with that (#547). Returns
    how many records were left out. One that fails (no room for the copy, a file that can't be read or written) is
    no longer passed over (#1205): the others are done, then NotRewritten says so. upto: only uploads up to that id
    (a deletion's retry, drop_imported). The manifest is read once an upload, and only an .xml with <HealthData in its
    head is written again (an upload of thousands of a portal's .xml files isn't read through rewrite each, #1205).
    The rewrite runs in a child process (_stripped, #1186), within its memory and time limit: one refused there (past
    its limit, or its child killed by the system under memory pressure) is a failure too, named in NotRewritten
    (#1545: it was passed over as one that can't be read, keeping its records unsaid); NotRewritten.refused names
    those uploads. skip: upload ids passed over (given up at start, drop_imported)."""
    from . import sandbox
    types = _left_out(on)
    failed, refused, full = [], [], False
    q = "SELECT id FROM uploads WHERE profile_id=? AND state='ready'" + (" AND id=?" if upload_id is not None else "") + \
        (" AND id<=?" if upto is not None else "") + " ORDER BY id"
    n = 0
    args = (pid,) + ((upload_id,) if upload_id is not None else ()) + ((upto,) if upto is not None else ())
    for (uid,) in db.execute(q, args).fetchall():
        try:   # any name (#1205: an iPhone in another language names it so, as "eksport.xml"; or "export (1).xml"), as
            entries = [e for e in uploads.ready_entries(db, pid, uid) if e["p"].lower().endswith(".xml")] \
                if uid not in skip else []   # the importer reads it: <HealthData in its head
        except (ValueError, TypeError, KeyError, AttributeError, crypto.KeyError_):   # its list of files can't be read
            failed.append(UNLISTED)
            continue
        for e in entries:
            rel = e["p"]
            try:
                if not _is_health(os.path.join(uploads.folder(pid, uid), e["f"])):
                    continue
                n += uploads.rewrite(db, pid, uid, rel, "server.cycle_tracking:_stripped", sorted(types))
            except sandbox.Refused:   # (#1545) past the child's limit, or killed: not passed over (a ValueError too)
                failed.append(REFUSED)
                refused.append(uid)
            except ValueError:   # not Apple Health's or not readable: its import refuses it (#547)
                continue
            except (uploads.UploadError, crypto.KeyError_, OSError) as e:
                failed.append(getattr(e, "child_type", None) or type(e).__name__)
                full = full or getattr(e, "full", False) or getattr(e, "errno", None) in NO_SPACE
    if failed:
        raise NotRewritten(failed, refused, full)
    return n


def strip_finished(db, pid, upload_id):
    """strip_uploads as an upload is finished. While the profile's setting can't be read, it keeps its cycle records and is
    noted, for a start that can read it (strip_old)."""
    if not unreadable(db, pid):
        return strip_uploads(db, pid, upload_id, on=is_on(db, pid))
    n = strip_uploads(db, pid, upload_id, on=True)
    with dbm.transaction(db):
        _set_refusals(db, {**_refusals(db), f"u{upload_id}": 1})
    return n


REFUSED = "Refused"   # (#1545) NotRewritten's name for a rewrite the child was refused (sandbox.Refused)
UNTOLD = "UnreadableDatabase"   # (#1591) ... and for data a restore set aside whose database can't be read (_drop_aside)
UNSET = "UnreadableSetting"   # ... and for an upload of a profile whose cycle tracking setting can't be read
UNLISTED = "UnreadableList"   # ... and for an upload whose list of files can't be read
NO_SPACE = (errno.ENOSPC, errno.EDQUOT)   # (strip_old) the one failure that stops it


class NotRewritten(uploads.UploadError):
    """(#1205) An uploaded Apple Health export that couldn't be written again without what isn't kept: most often no
    room for the copy (507), or one the child was refused (#1545, REFUSED alone: 422)."""
    def __init__(self, failed, refused=(), full=False):
        from . import sandbox
        files, untold = [f for f in failed if f != UNTOLD], failed.count(UNTOLD)
        on = "phone" if config.PHONE else "server"
        why = ([f"most often there isn't room on the {on}'s disk for the copy"] if set(files) - {REFUSED, UNSET, UNLISTED} else []) + \
            ([f"the file needed more time or memory than this {on} allows"] if REFUSED in files else [])
        # (phone mode) no reader, or it was stopped: nothing to do with the file, and more room is no help
        unread = next((say for name, say in (("NoReader", sandbox.NO_READER_SAID), ("Stopped", sandbox.STOPPED_SAID)) if name in files), None)
        said = [f"{len(files)} uploaded Apple Health export(s) couldn't be written again without the records they "
                f"mustn't keep ({', '.join(sorted(set(files)))}){': ' if why else ''}{', or '.join(why)}."] if files else []
        if untold:   # (#1591) (its words are the app's own: only the failures' types)
            said.append(f"The data a restore set aside in {untold} folder(s) wasn't reached: the database set aside with "
                        "it can't be read, so whose it is can't be told.")
        self.said = unread or " ".join(said)
        super().__init__(self.said, 507 if set(failed) - {REFUSED} and not unread else 422)
        self.failed, self.refused, self.full = failed, list(refused), full   # full: no space for a copy


REFUSALS = "cycle_refused"   # meta, sealed (#1545): {what was refused at start: how many starts refused it}
TRIES = 3   # ... and how many starts try it before it's given up at start


def _refusals(db):
    """(#1545) What a start's rewrite was refused, by key ("s<upload id>": strip_old's; "d<upload id>": a deletion's;
    "a<path in DATA_DIR>": a file a restore set aside, _drop_aside's), and how many starts refused it; "u<upload id>":
    one strip_old couldn't read. Sealed, as _owed
    is: a deletion's says which profile tracked its cycle (#935)."""
    v = dbm.meta_get(db, REFUSALS)
    try:
        return _refusals_in(json.loads(crypto.dec(v))) if v else {}
    except UNREAD + (RecursionError,):
        return {}


def _refusals_in(got):
    return {str(k): int(n) for k, n in got.items()}


def _set_refusals(db, v):
    _set_note(db, REFUSALS, v)




def _given_up(db, kind):
    """(#1545) The keys of one kind ("s", "d", "a") refused at TRIES starts: not tried at start again."""
    return {k[1:] for k, n in _refusals(db).items() if k[0] == kind and n >= TRIES}


def _refused_again(db, keys):
    """(#1545) One more start refused each key, once however many of its files were: said once for those given up
    now (no profile, upload or path named: #935). Returns the keys given up now."""
    v, keys = _refusals(db), set(keys)
    for k in keys:
        v[k] = v.get(k, 0) + 1
    _set_refusals(db, v)
    now = {k for k in keys if v[k] >= TRIES}
    if now:
        print(f"{len(now)} uploaded Apple Health export(s) couldn't be written again without the records they mustn't keep: "
              f"the file needed more time or memory than this server allows, at {TRIES} starts. It isn't tried again at "
              "start; removing the upload, or deleting the cycle data again, tries it once more.", flush=True)
    return now


def _tidy_refusals(db, drop=()):
    """(#1545) The refusals noted, less those keys (drop: done since) and those of an upload or a file that's gone."""
    v = _refusals(db)
    ids = [int(k[1:]) for k in v if k[0] in "sdu" and k[1:].isdigit()]
    ready = {str(r[0]) for r in db.execute("SELECT id FROM uploads WHERE state='ready' AND id IN (SELECT value FROM json_each(?))",
                                           (json.dumps(ids),))}
    keep = {k: n for k, n in v.items() if k not in drop and
            (k[1:] in ready if k[0] in "sdu" else os.path.isfile(os.path.join(config.DATA_DIR, k[1:])))}
    if keep != v:
        _set_refusals(db, keep)


STRIPPED = "uploads_health_stripped_3"   # meta: how far strip_old has got, "<the highest upload id then>:<done to>"
STRIPPED_1 = "uploads_health_stripped"   # (#555's: done with an export.xml's alone; #1205 reads every upload again)
STRIPPED_2 = "uploads_health_stripped_2"   # (#1205's: without the other reproductive records, #1239.5 reads every upload again)


def strip_old(db):
    """At start-up (main.py), once for each upload: strip_uploads over the uploads an older version kept as they came
    (#555: before it, an Apple Health export.xml was kept with its sexual activity, and its cycle records whatever
    tracking was), or that a backup made by one brings back: sexual activity always, cycle records and basal body
    temperature where tracking is off, or was when it was made (before it was last turned on, or before the latest
    deletion asked: _kept_on). The uploads there at the first start that has this (up to the highest id given then) are each read once, in order, the meta row saying how far it got, so a stop part-way goes on from there and a
    later start reads none; an upload finished since was written so as it was finished. The row is in the database the
    uploads are, so a backup restored from before it has none, and its uploads are read at the next start. Returns how
    many records were left out; one that fails is said, and the next start goes on from it (#1205). The mark is
    #1205's own (STRIPPED): #555's read only files named export.xml and passed over one that failed, so an Apple Health
    export called otherwise ("eksport.xml", "export (1).xml"), or a turn-off's rewrite that failed, kept its records
    after a version with #555 had started; every upload is read once again at the first start with #1205, and again
    at the first start with #1239.5 (pregnancy, contraceptive, lactation and the other reproductive records, kept
    before it whatever tracking was).

    An upload that can't be read or written (its list, a file's key, the file gone or closed to the app, a disk error)
    holds up no other: noted, and tried again at every start. Only no space for a copy stops here, the rest owed."""
    from . import repairs
    dbm.meta_set(db, STRIPPED_1, None)
    dbm.meta_set(db, STRIPPED_2, None)
    try:
        upto, done = (int(x) for x in (dbm.meta_get(db, STRIPPED) or "").split(":"))
    except ValueError:   # (none yet: the first start)
        upto, done = db.execute("SELECT COALESCE(MAX(id), 0) FROM uploads").fetchone()[0], 0
        dbm.meta_set(db, STRIPPED, f"{upto}:0")
    n = 0
    _tidy_refusals(db)
    given_up = {int(x) for x in _given_up(db, "s")}
    again = [int(k[1:]) for k in _refusals(db) if k[0] in "su" and int(k[1:]) not in given_up]   # (#1545) refused before
    left = {k[1:] for k in _refusals(db) if k[0] == "s" and int(k[1:]) in given_up}
    for r in db.execute("SELECT id, profile_id, created FROM uploads WHERE state='ready' AND (id>? AND id<=? OR id IN "
                        "(SELECT value FROM json_each(?))) ORDER BY id", (done, upto, json.dumps(again))).fetchall():
        try:
            if r["id"] not in given_up:
                unset = unreadable(db, r["profile_id"])
                n += strip_uploads(db, r["profile_id"], r["id"], on=unset or _kept_on(db, r["profile_id"], r["created"]))
                if unset:   # whether it keeps its cycle records isn't known: noted, as below, to be read again
                    raise NotRewritten([UNSET])
                if r["id"] in again:   # (written at last)
                    _tidy_refusals(db, {f"s{r['id']}", f"u{r['id']}"})
        except NotRewritten as e:
            failed = set(e.failed)
            if e.full:   # (#1205) not passed over: said, and the next start goes on from this one
                print(f"{e.said} It's tried again at the next start.", flush=True)
                repairs.tried(db, "cycle.strip", left, owed=True)
                return n
            left.add(str(r["id"]))
            if failed - {REFUSED}:   # noted before the mark passes it
                v = _refusals(db)
                if f"u{r['id']}" not in v:
                    _set_refusals(db, {**v, f"u{r['id']}": 1})
                print(f"{e.said} It's tried again at the next start.", flush=True)
            # (#1545) refused alone: noted, and the next upload goes on; tried again at the next start, TRIES in all
            elif not _refused_again(db, [f"s{r['id']}"]):
                print(f"{e.said} It's tried again at the next start.", flush=True)
        if done < r["id"] <= upto:
            dbm.meta_set(db, STRIPPED, f"{upto}:{r['id']}")
    if done < upto:
        dbm.meta_set(db, STRIPPED, f"{upto}:{upto}")
    repairs.tried(db, "cycle.strip", left)
    return n


def repair_state(db):
    """strip_old's; and restored's: the deletions owed, the notes and settings that can't be read (repairs.py)."""
    def waiting():
        upto, _, done = (dbm.meta_get(db, STRIPPED) or "").partition(":")
        return not done or int(done) < int(upto)
    from . import repairs
    return repairs.state(db, {"cycle.strip": waiting,
                              "cycle.notes": lambda: _unread(db) or _owed(db)})


def _kept_on(db, pid, created):
    """(strip_old) Whether an upload an older version kept may hold cycle records: only one made while tracking is on as
    it is now, after it was last turned on ("since") and after the latest deletion asked ("purge_at"), each strictly
    (the same second can't be told apart). One made before (while it was off, or before a deletion the older version
    said was done but didn't write it again: another file name, a rewrite it passed over) holds none (#1205)."""
    v = setting(db, pid)
    since, purged = v.get("since"), v.get("purge_at")
    return bool(v.get("on")) and isinstance(since, int) and created > since and \
        (not isinstance(purged, int) or created > purged)


def _left_out(on):
    """The record types an uploaded Apple Health export never holds as the app keeps or hands it out (HealthKit
    identifiers, lower-cased): sexual activity always, and without cycle tracking on (or, in an export, its box
    ticked) every cycle record and basal body temperature."""
    return cycle.HAE_NEVER | (set() if on else set(cycle.HAE) | cycle.HAE_ALSO)


def _stripped(pieces, write, types):
    """strip_uploads' rewrite of an Apple Health export, run in a child process (uploads.rewrite, #1186): its memory
    and time are bounded there, as an import's are, whatever the file holds."""
    from .importers import apple_health
    return apple_health.without(_health_data(pieces), write, set(types))


def _peek(pieces):
    """(whether a file's pieces are an Apple Health export's: <HealthData in its head, its pieces all the same)."""
    from .importers import apple_health
    head, it = bytearray(), iter(pieces)
    for piece in it:
        head += piece
        if b"<HealthData" in head or len(head) > apple_health.HEAD_BYTES:
            break
    return b"<HealthData" in head, itertools.chain([bytes(head)], it)


def _is_health(path):
    """(strip_uploads) Whether a sealed upload file is an Apple Health export: <HealthData in its head, read alone."""
    pieces = crypto.iter_file(path)
    try:
        return _peek(pieces)[0]
    finally:
        pieces.close()


def _health_data(pieces):
    """An uploaded .xml file's pieces, refused (ValueError) unless it's an Apple Health export: <HealthData in its head."""
    health, pieces = _peek(pieces)
    if not health:
        raise ValueError("not an Apple Health export")
    yield from pieces


def handed_out(rel, path, cycle_ticked, lock=None):
    """One of an upload's files (path: its sealed file) as Export everything hands it out (#1205), a piece at a time:
    an Apple Health export (any .xml with <HealthData in its head, as strip_uploads takes) without its cycle records
    and basal body temperature unless the export's cycle box is ticked (with tracking on: while it's on, the upload
    keeps them, #555), as cycle/cycle.json is left out then; anything else as it's kept. One that stops being readable
    part-way is cut there: what's handed out holds none of them either way. The export is read in a child process
    (uploads.handed_on, #1186), as strip_uploads' rewrite is, never in the server's: one refused there (its memory, or
    its time, which grows with the file: uploads.HANDING_RATE) is cut there too. lock: uploads.account_handouts, held
    while the child runs: one hand-out child at a time per account, beside its one rewrite child (account_rewrites)."""
    if cycle_ticked or not rel.lower().endswith(".xml") or not _is_health(path):
        return crypto.iter_file(path)
    return _cut(uploads.handed_on(path, "server.cycle_tracking:_handed", sorted(_left_out(False)), lock=lock))


def _handed(pieces, types):
    """handed_out's reading of an Apple Health export, run in a child process (uploads.handed_on, #1186)."""
    from .importers import apple_health
    return apple_health.stripped(_health_data(pieces), set(types))


def _cut(pieces):
    from . import sandbox
    try:
        yield from pieces
    except ValueError as e:
        if isinstance(e, (sandbox.NoReader, sandbox.Stopped)):   # (phone mode) not the file's doing: never a shorter export
            raise
        return


def drop_imported(db, pid, who=None, ip=None, start=False, full=None):
    """Delete every cycle record uploaded exports brought this profile: the imports' own, and those in an import's
    preview still waiting to be confirmed (its sealed file is written again without them; one that held nothing else
    is cancelled, its upload removed, as who would with Cancel, #539). Called once the change has committed
    (routes_cycle.py), since a preview read again holds its lock while it waits to write (jobs.freshen): each preview
    is written again under that lock, so neither writes back what the other took out, and not for a job saved or
    cancelled meanwhile (jobs.rewrite_preview, #526). One being saved is written again too, so a stop then puts back a
    review without them (jobs.recover); the save, which may have read it already, asks covers. An export still
    being read asks again under the same lock before its preview is written (jobs._import), so one that gets there
    meanwhile is seen here (#539). Then every
    Apple Health export the profile's uploads hold is written again without them (strip_uploads, #555). Only then is
    the profile's part owed taken off (_owe, #1205): returns whether it was, False when a rewrite failed (kept owed, so
    the page says so and each start tries again). Owed, it does only what there was when the deletion was asked (the
    ids _owe noted): a start's retry leaves alone what was uploaded, imported or read for review since. (#1591) Its
    job rows count them no more (_uncount), and the profile's data a restore set aside is done as well (_drop_aside).
    start (restored: at start, or a restore): a file the child was refused is noted, and one refused at TRIES starts
    isn't tried at start again (#1545: each could take the child's whole time while start-up holds the app's lock);
    the deletion stays owed (not done, on the page) until it's written, by a deletion asked again, or gone.
    full: a list pid is added to where there was no room for a copy: what a later start can finish, once there is."""
    from . import export, jobs
    lim = _owed(db).get(int(pid))
    up_to, imp_to, job_to = lim or (None, None, None)
    _drop_files(imported_dir(pid), imp_to)
    unread, unwritten, room = [], [], True   # unwritten: the reviews that couldn't be read or written, as they were (_drop_aside's too)
    export.strip_uploads(db, pid, cycle=False, upto=up_to, left=unread)   # and an export of Sanguity's uploaded here, its cycle/cycle.json (#918)
    q = "SELECT id FROM jobs WHERE profile_id=? AND (state IN ('preview', 'running') OR state='queued' AND stage='saving')"
    waiting = "(state='preview' OR state IN ('queued', 'running') AND stage='saving')"
    for (jid,) in db.execute(q + ("" if job_to is None else " AND id<=?"), (pid,) + (() if job_to is None else (job_to,))).fetchall():
        with jobs.preview_lock(jid):
            r = db.execute(f"SELECT state, summary FROM jobs WHERE id=? AND {waiting}", (jid,)).fetchone()
            if not r:
                continue
            path = jobs.preview_path(pid, jid)
            try:
                held = json.loads(crypto.read_file(path))
                report = json.loads(crypto.dec(r["summary"])) if r["summary"] else None
                counts = report.get("counts") if isinstance(report, dict) else None
                had = (held.get("watch") or {}).pop("cycle", None) is not None
                had = had or isinstance(counts, dict) and "cycle" in counts   # (a stop between its file and its summary)
                nothing = jobs._holds_nothing(held)
            except FileNotFoundError:   # (none yet: its columns to be matched)
                continue
            except (OSError, KeyError) + UNREAD + _too_deep() as e:   # it may hold them (not a review's shape neither): not done
                unwritten.append(type(e).__name__)
                continue
            if nothing and r["state"] == "preview" and not jobs._first_pull(db, jid):   # an upload of cycle records only
                jobs._cancel(db, pid, jid, who, ip)   # (#539), or one left holding nothing whatever it held (#542)
            elif had:
                try:
                    if jobs.rewrite_preview(db, jid, path, held) and isinstance(counts, dict) and \
                            counts.pop("cycle", None) is not None:   # nor counted
                        # and read again without them (#534): what's new then
                        db.execute(f"UPDATE jobs SET summary=? WHERE id=? AND {waiting}", (crypto.enc(json.dumps({**report, "stamp": None})), jid))
                        jobs.freshen_held(db, pid, jid)
                except OSError as e:
                    unwritten.append(type(e).__name__)
                    room = room and e.errno not in NO_SPACE
    _uncount(db, pid, job_to)
    if start:
        _tidy_refusals(db)
    skip = {int(x) for x in _given_up(db, "d")} if start else set()
    skip_aside = _given_up(db, "a") if start else set()
    errs = [NotRewritten([UNLISTED] * len(unread) + unwritten, full=not room)] if unread or unwritten else []
    keys, passed = [], 0
    try:   # the exports uploaded, written again without them (#555)
        strip_uploads(db, pid, upto=up_to, skip=skip)
    except NotRewritten as e:
        errs.append(e)
        keys += [f"d{u}" for u in e.refused]
    try:   # and what a restore set aside (#1591)
        passed = _drop_aside(db, pid, lim, skip_aside)
    except NotRewritten as e:
        errs.append(e)
        keys += e.refused
    gave = _refused_again(db, keys) if start and keys else set()   # (#1545)
    if any(f != REFUSED for e in errs for f in e.failed) or set(keys) - gave:   # (what's still tried)
        print(f"Deleting cycle records: {' '.join(e.said for e in errs)} It's tried again at the next start.", flush=True)   # (no profile named, #935)
    held = passed or skip and db.execute(   # (#1545) given up at start: not done yet
        "SELECT 1 FROM uploads WHERE profile_id=? AND state='ready' AND id IN (SELECT value FROM json_each(?))"
        + ("" if up_to is None else " AND id<=?"), (pid, json.dumps(sorted(skip))) + (() if up_to is None else (up_to,))).fetchone()
    if full is not None and any(e.full for e in errs):
        full.append(int(pid))
    if errs or held:
        with dbm.transaction(db):   # owed still, whatever another deletion's run did meanwhile
            owed = _owed(db)
            if int(pid) not in owed:
                _set_owed(db, {**owed, int(pid): lim or _limits(db, pid)})
        return False
    mine = {str(r[0]) for r in db.execute("SELECT id FROM uploads WHERE profile_id=?", (pid,))}
    _tidy_refusals(db, {k for k in _refusals(db) if k[0] == "d" and k[1:] in mine or
                        k[0] == "a" and k[1:].split(os.sep)[1:3] == ["profiles", str(int(pid))]})   # (#1545) done
    _paid(db, pid, lim)
    return True


def _drop_files(d, upto):
    """(drop_imported) The imports' own cycle records in d (imported_dir's), up to import id upto (None: all), those an
    undo set aside too (watch_store._ASIDE), and d once it's empty."""
    if upto is None:
        shutil.rmtree(d, ignore_errors=True)
    elif os.path.isdir(d):
        from . import watch_store
        for n in os.listdir(d):
            m = watch_store._ASIDE.fullmatch(n)
            iid = m and m[2] or (n[:-5] if n.endswith(".json") and n[:-5].isdecimal() else None)
            if iid and int(iid) <= upto:
                os.remove(os.path.join(d, n))
        if not os.listdir(d):
            os.rmdir(d)


def _uncount(db, pid, job_to):
    """(#1591, drop_imported) The profile's saved, failed and cancelled jobs, up to job id job_to (None: all), count no
    cycle records: a saved import's "cycle" (#534) and a cancelled preview's counts kept them in the sealed summary, in
    every backup after, once the setting itself was forgotten (#935)."""
    q = "SELECT id, summary FROM jobs WHERE profile_id=? AND state IN ('done', 'failed', 'discarded') AND summary IS NOT NULL"
    with dbm.transaction(db):
        for r in db.execute(q + ("" if job_to is None else " AND id<=?"), (pid,) + (() if job_to is None else (job_to,))).fetchall():
            try:
                v = json.loads(crypto.dec(r["summary"]))
            except (ValueError, TypeError, crypto.KeyError_):
                continue
            if not isinstance(v, dict):
                continue
            counts = v["counts"] if isinstance(v.get("counts"), dict) else {}
            if [x for x in (v.pop("cycle", None), counts.pop("cycle", None)) if x is not None]:
                db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(v)), r["id"]))


EXPORTED = b'"note": "Menstrual cycle records'   # (_drop_aside) the head of an export's cycle/cycle.json (for_export's)


def _drop_aside(db, pid, lim, skip=()):
    """(#1591) The profile's data a restore set aside in the data folder (before-restore-<time>/profiles/<id>/,
    backup.replaced(), kept RESTORE_KEEP_DAYS), where it's this profile's (_same_profile: a backup from another copy
    of the install can give its number to another person, #1189), done as drop_imported does the live data, up to
    the ids the deletion covers (lim, _owe's; None: all): the imports' own cycle files deleted, each Apple Health
    export among its uploads written again without them, and sexual activity (as strip_uploads, in a child), an
    uploaded Sanguity export's cycle/cycle.json deleted (no row says which file it is there: found by its head), and
    a waiting preview's taken out. A folder whose database can't be read (whose profile it is can't be told) is left
    and is a failure too (UNTOLD). NotRewritten when one couldn't be, as strip_uploads (refused: the keys,
    "a<path in DATA_DIR>", _refusals'); skip: those keys passed over (given up at start, #1545). Returns how many
    were passed over. The phone and watch data a
    restore left (watch-restored-<time>/, the receiver's own before-restore-<time>/) isn't reached: the receiver
    deletes it as it takes it in, or it goes with its folder."""
    from . import backup, sandbox
    up_to, imp_to, job_to = lim or (None, None, None)
    types, failed, refused, passed, full = sorted(_left_out(False)), [], [], 0, False
    for r in backup.replaced():
        aside = os.path.join(config.DATA_DIR, r["name"])
        base = os.path.join(aside, "profiles", str(int(pid)))
        if r["kind"] != "data" or not os.path.isdir(base):
            continue
        same = _same_profile(db, pid, aside)
        if same is None:   # whose it is can't be told: left, and said (owed until it can be, or the folder goes)
            failed.append(UNTOLD)
        if not same:
            continue
        _drop_files(os.path.join(base, "watch", "cycle"), imp_to)
        for path in _numbered(os.path.join(base, "previews"), job_to):
            try:
                held = json.loads(crypto.read_file(path))
                had = (held.get("watch") or {}).pop("cycle", None) is not None
            except (OSError,) + UNREAD + _too_deep() as e:   # (as drop_imported: it may hold them)
                failed.append(type(e).__name__)
                continue
            if had:
                try:
                    crypto.write_file(path, crypto.utf8(json.dumps(held, separators=(",", ":"), ensure_ascii=False)))
                except OSError as e:
                    failed.append(type(e).__name__)
                    full = full or e.errno in NO_SPACE
        for folder in _numbered(os.path.join(base, "uploads"), up_to):
            for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
                path = os.path.join(folder, n)
                key = "a" + os.path.relpath(path, config.DATA_DIR)
                if n.endswith(".tmp") or not os.path.isfile(path):
                    continue
                if key[1:] in skip:
                    passed += 1
                    continue
                try:
                    kind = _head_kind(path)
                    if kind == "health":
                        with uploads._rewrite_lock(pid):
                            uploads.rewrite_file(path, "server.cycle_tracking:_stripped", types)
                    elif kind == "exported":
                        os.remove(path)
                except sandbox.Refused:
                    failed.append(REFUSED)
                    refused.append(key)
                except ValueError:   # (not readable: as strip_uploads leaves one)
                    continue
                except (crypto.KeyError_, OSError) as e:
                    failed.append(getattr(e, "child_type", None) or type(e).__name__)
                    full = full or getattr(e, "full", False) or getattr(e, "errno", None) in NO_SPACE
    if failed:
        raise NotRewritten(failed, refused, full)
    return passed


def _same_profile(db, pid, aside):
    """(_drop_aside) Whether the profile a restore set aside under this number is this one: the same identity in the
    database set aside with it (backup.identity, as backup._same_profiles tells them: its uid, or 'p<id>.<created>'
    from before the column); False where it has no such profile; None where that can't be read (none there, or not a
    database), so whose it is can't be told."""
    from . import backup
    try:
        con = sqlite3.connect(pathlib.Path(os.path.abspath(os.path.join(aside, "sanguity.db"))).as_uri() + "?mode=ro", uri=True)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(profiles)")}
            then = con.execute(f"SELECT {backup.identity(cols)} FROM profiles WHERE id=?", (int(pid),)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    now = db.execute("SELECT uid FROM profiles WHERE id=?", (int(pid),)).fetchone()
    return bool(then and now and then[0] == now[0])


def _numbered(d, upto):
    """(_drop_aside) The paths of d's entries named by a number, up to upto (None: all), in order."""
    names = [n for n in os.listdir(d) if n.isdigit()] if os.path.isdir(d) else []
    return [os.path.join(d, n) for n in sorted(names, key=int) if upto is None or int(n) <= upto]


def _head_kind(path):
    """(_drop_aside) "health" for an Apple Health export (<HealthData in its head), "exported" for a Sanguity export's
    cycle/cycle.json, else None: a sealed file's head, read alone."""
    pieces = crypto.iter_file(path)
    try:
        health, rest = _peek(pieces)
        return "health" if health else "exported" if EXPORTED in next(rest, b"")[:200] else None
    finally:
        pieces.close()


RESTORED = "cycle_restored"   # meta, sealed: the profiles a restore brought back cycle records of that it doesn't keep (#964)
_NOTES = {OWED: _owed_in, REFUSALS: _refusals_in, RESTORED: _pids}   # the notes _set_note writes, and how each is read


def restored(db, start=True):
    """(#964) A restore keeps each profile's tracking as it is today (backup._keep_access), and notes, sealed (nothing
    plain may say which profiles track their cycle, #935), the profiles whose cycle records the backup holds that
    today's tracking doesn't keep: off now, or a deletion asked for since. Those records go here as turning tracking
    off deletes them (drop_imported: an uploaded export's, every upload's, a review's): the note becomes the app's part
    owed (_owe, #1205), as turning it off notes it, and every profile owed is done, those a stop cut short or whose
    rewrite failed too. Run by the restore once its files are back, and at each start (start: drop_imported's, #1545).
    Returns how many profiles are done. While a profile's setting can't be read, what today's tracking keeps isn't known:
    it stays noted, its records and those set aside as they are. A note that can't be read: _ask_again."""
    from . import repairs
    with dbm.transaction(db):
        _ask_again(db)
        pids = _brought_back(db)
        wait = {p for p in pids if unreadable(db, p)}
        if pids - wait:
            now = {p: _asked(db, p) for p in pids - wait}
            _set_owed(db, {**_owed(db), **now})
            _set_note(db, RESTORED, sorted(wait))
            for p, lim in now.items():   # what the setting says it covers too: its numbers may be another database's
                v = setting(db, p)
                if v.get("purge"):
                    db.execute("UPDATE settings SET sealed=? WHERE key=? AND profile_id=? AND user_id IS NULL",
                               (crypto.enc(json.dumps({**v, "purge_upto": lim}, separators=(",", ":"))), KEY, p))
    done, full = 0, []
    for pid in sorted(_owed(db)):
        if not db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone():   # deleted since: nothing of it left
            with dbm.transaction(db):
                _set_owed(db, {p: lim for p, lim in _owed(db).items() if p != pid})
        elif drop_imported(db, pid, start=start, full=full):
            done += 1
    # what is owed still: no room for a copy, and a start with room finishes it; else what can't be read or written is left
    repairs.tried(db, "cycle.notes", _unread(db) + [f"deletion {p}" for p in _owed(db) if p not in full], owed=bool(full))
    return done


def summary_rows(db, pid, data, since, now):
    """The visit summary's "Cycle tracking" section (offered to owners and editors while tracking is on, unticked
    every time: routes_summary.py): the periods and other records since the "since" day, as recorded."""
    st = status(db, pid, "editor")
    if not st["on"] or (st["deletion"] and not st["deletion"]["done"]):
        return []
    from .summary import fmt_date   # (each app's own dates, in the summary's date format)
    rows = [{"when": s["from"], "title": s["title"], "text": cycle.words(s, fmt_date)[1]} for s in st["spans"]
            if max(p["to"] for p in s.get("periods") or [s]) > since]
    rows += [{"when": m["day"], "title": m["title"], "text": m.get("app") or ""} for m in st["marks"] if m["day"] > since]
    return sorted(rows, key=lambda r: r["when"], reverse=True)


def unread(db, pid):
    """Whether summary_rows leaves something out because it can't be read: cycle.json, an import's file, or a record
    in one with no day (or of no kind) it can be listed by."""
    st = status(db, pid, "editor")
    if not st["on"] or (st["deletion"] and not st["deletion"]["done"]):
        return False
    p, doc, recs = path(db, pid), read(db, pid), []
    if doc is None and os.path.isfile(p):
        return True
    if doc and doc.get("on"):
        recs = doc.get("records", [])
        if not isinstance(recs, list):
            return True
    d = imported_dir(pid)
    for i, in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchall():
        f = imported_path(pid, i)
        if os.path.isdir(d) and os.path.isfile(f):
            try:
                v = json.loads(crypto.read_file(f))
            except (OSError, ValueError, crypto.KeyError_) + _too_deep():
                return True
            if not isinstance(v, list):
                return True
            recs = recs + v
    return any(not isinstance(r, dict) or r.get("kind") not in cycle.LABEL or not cycle._d(r.get("day")) for r in recs)


SUMMARY_SECTION = ("cycle", "Cycle tracking (as recorded by the phone apps)")


def for_export(db, pid):
    """The records an export carries when its cycle box is ticked: None while tracking is off (or a deletion is
    waiting), else {"spans", "marks"} in the page's shape, with what each one says in words."""
    st = status(db, pid, "editor")
    if not st["on"] or (st["deletion"] and not st["deletion"]["done"]):
        return None
    return {"note": "Menstrual cycle records from the phone apps, as recorded: Sanguity doesn't predict or interpret them.",
            "spans": st["spans"], "marks": st["marks"]}
