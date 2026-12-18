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
from datetime import timedelta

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


FLAGS = ("H", "L", "A")   # ranges.read_flag's: high, low, flagged by the report without saying which way


def _join(s):
    """(#1540) (unit, factor) a series is shown in, joined to its test's first series (units.annotate), as
    summary._series checks it; None."""
    from . import summary as vs
    j = s.get("join")
    if isinstance(j, list) and len(j) == 2 and isinstance(j[0], str) and j[0] and vs._num(j[1]) \
            and vs.common.finite(j[1]) and j[1] > 0:
        return j[0], j[1]
    return None


def _ahead(s, after):
    """A series' results dated after `after`, as importers.ahead_of_today counts them (#1356)."""
    return sum(1 for x in (s.get("pts") or []) + (s.get("txt") or [])
               if isinstance(x, (list, tuple)) and x and isinstance(x[0], str) and x[0][:10] > after)


def flagged(data, rcfg, ids, today):
    """([results of the imports ids (None: every import) whose flag by the one rule is H, L or A, newest day first, then
    by name], how many of their results are dated after today + 1 day). Each result is read and judged as the visit
    summary judges it (summary._pt, _judged: ranges.judge; a joined series in its first series' unit, what was
    reported kept, #1540), so a range from Settings says so (source "settings"). Not listed: the phone's and watch's
    series, a result on no lab day (unlisted, #950), one dated ahead, and one an older import has too: a "Same result"
    link already left the newer out (crossmatch.apply); a copy not linked, which the page shows once
    (crossmatch.copies), is listed from the oldest import that has it. rcfg: ranges.config()."""
    from . import summary as vs
    after = (today + timedelta(days=1)).isoformat()
    oldest, mine, ahead = {}, [], 0
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"] or s.get("watch") \
                or not isinstance(s.get("imp"), int):
            continue
        name, unit, imp = s["name"], s.get("unit") or "", s["imp"]
        new = ids is None or imp in ids
        if new:
            ahead += _ahead(s, after)
        pts, judged = [vs._pt(raw) for raw in s.get("pts") or []], False
        if (j := _join(s)):
            moved = [vs.convert(vs._judged(p, name, unit, rcfg), unit, j[0], j[1], 0.0) for p in pts]
            if all(q is not None for q in moved):
                pts, unit, judged = moved, j[0], True
        apart = s.get("apart") if isinstance(s.get("apart"), dict) else {}
        unlisted = s.get("unlisted") if isinstance(s.get("unlisted"), dict) else {}
        for n, p in enumerate(pts):
            if not p["d"]:
                continue
            key = (name, unit, p["t"], p["v"], p["text"], p["lo"], p["hi"], p["flag"], p["edge"], apart.get(str(n)))   # _series' copy key
            oldest[key] = min(oldest.get(key, imp), imp)
            if new and not unlisted.get(str(n)) and p["d"] <= after:
                mine.append((key, imp, name, unit, p, judged))
    out = []
    for key, imp, name, unit, p, judged in mine:
        if oldest[key] != imp:
            continue   # an older import has it: the page shows it once, as that one's
        q = p if judged else vs._judged(p, name, unit, rcfg)
        f = str(q["flag"] or "").upper()[:1]
        if f not in FLAGS:
            continue
        out.append({"series": name, "unit": unit, "t": p["t"], "day": p["d"], "value": vs.value_text(q), "v": q["v"],
                    "flag": f, "lo": q["lo"], "hi": q["hi"], "edge": q["edge"] or "",
                    "range": vs.range_words(q["lo"], q["hi"], q["edge"]), "source": q["rs"], "imp": imp,
                    **({"reported": q["reported"]} if q.get("reported") else {})})
    out.sort(key=lambda e: (e["series"].casefold(), e["imp"]))
    out.sort(key=lambda e: e["day"], reverse=True)
    return out, ahead
