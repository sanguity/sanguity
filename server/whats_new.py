"""What's new since the last import (#1670, whats-new 1; schema step NEWS): each account's own marker on each profile it
can see, and what the imports since it brought.

The marker is the newest import the account had been shown when it last said Done to What's new, and when (news_seen).
An import is new to the account when its id is greater (ids only grow and never come again, db.py versions 37 and 39)
and someone else brought it: not typed in by the account (imports.created_by), not an upload or a pull it started or
saved (its job's created_by or confirmed_by), and never the setup build's rebuild, which stores every record again. An
import of nothing (no event, lab series, document or watch data) isn't news. So:
  - a membership starts at its profile's newest import (start(), wherever one is made; step NEWS for those there
    already): nothing already there is new to someone newly given access;
  - an import undone takes what it brought with it, and its id stays below a marker set after it;
  - a restore keeps today's markers (backup.ACCESS_TABLES); imports made after it are numbered past today's highest;
  - the marker goes when the account's access to the profile ends (drop_without_access); given access again, it
    starts at the newest import again.
No row (the demo's visitor, an account given access by hand): nothing is new.
"""
from . import db as dbm


def start(db, uid, pid):
    """A membership was just made (call it in that transaction): the account starts at the profile's newest import.
    One there already stays (a role changed)."""
    db.execute("""INSERT OR IGNORE INTO news_seen(user_id, profile_id, import_id, at)
                  SELECT ?, ?, COALESCE(MAX(id), 0), ? FROM imports WHERE profile_id=?""", (uid, pid, dbm.now(), pid))


def marker(db, uid, pid):
    """{"import", "at"} of the account's marker on pid (at: real seconds), or None."""
    r = db.execute("SELECT import_id, at FROM news_seen WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone()
    return {"import": r[0], "at": r[1]} if r else None


def new_imports(db, uid, pid):
    """The ids of pid's imports new to uid, oldest first ([] with no marker)."""
    m = marker(db, uid, pid)
    if m is None:
        return []
    from . import watch_store
    rows = db.execute(
        """SELECT i.id, EXISTS(SELECT 1 FROM events WHERE import_id=i.id) OR EXISTS(SELECT 1 FROM series WHERE import_id=i.id)
                  OR EXISTS(SELECT 1 FROM documents WHERE import_id=i.id)
           FROM imports i WHERE i.profile_id=? AND i.id>? AND i.origin!='build' AND i.created_by IS NOT ?
           AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.profile_id=i.profile_id AND j.import_id=i.id
                          AND (j.created_by=? OR j.confirmed_by=?))
           ORDER BY i.id""", (pid, m["import"], uid, uid, uid)).fetchall()
    return [r[0] for r in rows if r[1] or watch_store.has_import(pid, r[0])]


def mark(db, uid, pid, upto):
    """Done: the account had been shown pid's imports up to id upto. The marker moves there, never back (a page loaded
    earlier sends an older one) and never past the profile's own newest import (an id from elsewhere moves nothing on);
    made when there's none. Not logged: it records what one person looked at, not a change to the profile."""
    with dbm.transaction(db):
        newest = db.execute("SELECT COALESCE(MAX(id), 0) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
        was = marker(db, uid, pid)
        to = max(was["import"] if was else 0, min(max(int(upto), 0), newest))
        db.execute("""INSERT INTO news_seen(user_id, profile_id, import_id, at) VALUES(?, ?, ?, ?)
                      ON CONFLICT(user_id, profile_id) DO UPDATE SET import_id=excluded.import_id, at=excluded.at""",
                   (uid, pid, to, dbm.now()))


def drop_without_access(db):
    """Delete every marker whose account no longer has access to its profile (accounts.end_lost_access). Returns how many."""
    return db.execute("""DELETE FROM news_seen WHERE NOT EXISTS (SELECT 1 FROM memberships m
                         WHERE m.user_id = news_seen.user_id AND m.profile_id = news_seen.profile_id)""").rowcount
