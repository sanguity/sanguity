"""A save from an older page is refused, not applied (#1563). An item a page changes whole (a follow-up, a records
request, a family history entry of one's own, a medication's schedule line, a medication of one's own or one's change
to one of the records, an insurance plan, a bill) is listed with its version ("rev": rev()), which the page sends back
with its change ("was"); the change's transaction compares it with the row's as saved now (check(), held()), and
another, someone having saved it since, is refused (409, CHANGED) rather than put back over their change. Not sent (a
tab left open across the upgrade): refused the same, to load it again, as every page sends it. An item with no row yet
(a medication of the records not changed) has NONE.

The version is the row's stored body hashed with its changed stamp, not the stamp alone (a second's resolution: two
saves in one second share it): every save encrypts the body afresh, with a new nonce, so each has its own. The
journal's is its entry as listed (journal.version, #1206), checked here too (same()), as a logged dose's is."""
import hashlib

from fastapi import HTTPException

CHANGED = "Someone changed this since you opened it: load it again to see their change, then make yours."
NONE = ""


def rev(row, more=()):
    """A row's version (its body and changed columns, and more: those a change sets without the body, a schedule line's
    Remind me and paused)."""
    return hashlib.sha256("\n".join(str(row[k]) for k in ("body", "changed", *more)).encode()).hexdigest()[:20]


def same(was, now, said=CHANGED):
    """409 (said) when a version was sent (was) and the item's now is another; call inside the change's transaction."""
    if was is not None and was != now:
        raise HTTPException(409, said)


def held(was, now):
    """409 unless was is the item's version now (none sent: refused too); call inside the change's transaction."""
    if was != now:
        raise HTTPException(409, CHANGED)


def check(db, table, pid, rid, was, more=()):
    """409 unless was is row rid's version (none sent: refused too) for the profile's row in table (a name from the
    code, never the request's; more: rev()'s); no such row: nothing here (the route says it isn't found)."""
    r = db.execute(f"SELECT {', '.join(('body', 'changed', *more))} FROM {table} WHERE id=? AND profile_id=?", (rid, pid)).fetchone()
    if r is not None:
        held(was, rev(r, more))
