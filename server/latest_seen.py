"""What's new on Labs -> Latest (#1259): each account's own marker on each profile it can see (schema version 60).

The marker is the newest import the account had been shown when it last left Latest (another view or tab, another
profile, the page closed), and when that was. A lab result is new to the account when it arrived after that: its
import is newer than the marker (by id: ids only grow and never come again, db.py versions 37 and 39) and the account
didn't type it in itself (imports.created_by, #325). An old result loaded today is new; one typed in by someone else
too. So:
  - an import undone takes its results with it, and none comes back newer: its id stays below the marker;
  - "remove the records of a kind" undone puts them back in their own imports, as old as they were;
  - a restore keeps today's markers (backup.ACCESS_TABLES) and counts imports on past today's highest id, so the
    backup's imports are as seen as they were; only what arrives after it is new;
  - results that really come again (imported again, pulled again) come in a new import, so they are new.
With no marker yet (the account hasn't left Latest on the profile), nothing is new. The marker goes when the account's
access to the profile ends (drop_without_access): given access again, it starts with nothing new, as at a first look.
"""
from . import clock, db as dbm


def state(db, uid, pid):
    """{"seen": {"import", "at"} or None, "new": [ids of the profile's imports with lab results new to the account]}."""
    r = db.execute("SELECT import_id, at FROM latest_seen WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone()
    if r is None:
        return {"seen": None, "new": []}
    new = [x[0] for x in db.execute(
        """SELECT i.id FROM imports i WHERE i.profile_id=? AND i.id>? AND i.created_by IS NOT ?
           AND EXISTS(SELECT 1 FROM results WHERE import_id=i.id) ORDER BY i.id""", (pid, r["import_id"], uid))]
    return {"seen": {"import": r["import_id"], "at": clock.shown(r["at"])}, "new": new}   # (#1751: the day on the page's clock)


def leave(db, uid, pid, upto):
    """The account left Latest on pid having been shown the profile's imports up to id upto (the newest its page had):
    the marker moves there, never back (a page loaded earlier, closing late, sends an older one), and never past the
    profile's own newest import (an id from elsewhere moves nothing on). Returns state()."""
    with dbm.transaction(db):
        newest = db.execute("SELECT COALESCE(MAX(id), 0) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
        was = db.execute("SELECT import_id FROM latest_seen WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone()
        to = max(was[0] if was else 0, min(max(int(upto), 0), newest))
        db.execute("""INSERT INTO latest_seen(user_id, profile_id, import_id, at) VALUES(?, ?, ?, ?)
                      ON CONFLICT(user_id, profile_id) DO UPDATE SET import_id=excluded.import_id, at=excluded.at""",
                   (uid, pid, to, dbm.now()))
    return state(db, uid, pid)


def drop_without_access(db):
    """Delete every marker whose account no longer has access to its profile (removed by an owner, or left it), as
    calendar feeds go (#590): given access again, the account starts as at a first look, not from a marker of its
    earlier access. Called with them (accounts.end_lost_access). Returns how many."""
    return db.execute("""DELETE FROM latest_seen WHERE NOT EXISTS (SELECT 1 FROM memberships m
                         WHERE m.user_id = latest_seen.user_id AND m.profile_id = latest_seen.profile_id)""").rowcount
