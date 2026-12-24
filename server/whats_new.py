"""What's new since the last import (#1670, whats-new 1; schema step NEWS): each account's own marker on each profile it
can see, and what the imports since it brought.

The marker is the newest import the account had been shown when it last said Done to What's new, and when (news_seen).
An import is new to the account when its id is greater (ids only grow and never come again, db.py versions 37 and 39)
and someone else brought it: not typed in by the account (imports.created_by), not an upload or a pull it started or
saved (its job's created_by or confirmed_by), and never the setup build's rebuild, which stores every record again. An
import of nothing (no event, lab series, document or watch data) isn't news; to a viewer, nor is one of menstrual cycle
records alone, which only owners and editors are told of (watch_store.shows). Who brought one is `brought()`'s, which
the notification of new records reads (notify.imported, whats-new 4). So:
  - a membership starts at its profile's newest import (start(), wherever one is made; step NEWS for those there
    already): nothing already there is new to someone newly given access;
  - an import undone takes what it brought with it, and its id stays below a marker set after it;
  - a restore keeps today's markers (backup.ACCESS_TABLES); imports made after it are numbered past today's highest;
  - the marker goes when the account's access to the profile ends (drop_without_access); given access again, it
    starts at the newest import again.
No row (the demo's visitor, an account given access by hand): nothing is new.
"""
import collections, json, threading
from datetime import timedelta

from . import clock, db as dbm, units


def start(db, uid, pid):
    """A membership was just made (call it in that transaction): the account starts at the profile's newest import.
    One there already stays (a role changed)."""
    db.execute("""INSERT OR IGNORE INTO news_seen(user_id, profile_id, import_id, at)
                  SELECT ?, ?, COALESCE(MAX(id), 0), ? FROM imports WHERE profile_id=?""", (uid, pid, dbm.now(), pid))


def marker(db, uid, pid):
    """{"import", "at"} of the account's marker on pid (at: real seconds), or None."""
    r = db.execute("SELECT import_id, at FROM news_seen WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone()
    return {"import": r[0], "at": r[1]} if r else None


EDITS = ("owner", "editor")   # the roles that see cycle records (cycle_tracking.status)


def new_imports(db, uid, pid):
    """The ids of pid's imports new to uid, oldest first ([] with no marker)."""
    m = marker(db, uid, pid)
    if m is None:
        return []
    from . import watch_store
    rows = db.execute(
        """SELECT i.id, EXISTS(SELECT 1 FROM events WHERE import_id=i.id) OR EXISTS(SELECT 1 FROM series WHERE import_id=i.id)
                  OR EXISTS(SELECT 1 FROM documents d WHERE d.profile_id=i.profile_id AND d.import_id=i.id)   -- (its profile's index)
           FROM imports i WHERE i.profile_id=? AND i.id>? AND i.origin!='build' AND i.created_by IS NOT ?
           AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.profile_id=i.profile_id AND j.import_id=i.id
                          AND (j.created_by=? OR j.confirmed_by=?))
           ORDER BY i.id""", (pid, m["import"], uid, uid, uid)).fetchall()
    alone = [r[0] for r in rows if not r[1] and watch_store.has_import(pid, r[0])]   # watch data and nothing else
    if alone:
        role = db.execute("SELECT role FROM memberships WHERE user_id=? AND profile_id=?", (uid, pid)).fetchone()
        if not role or role[0] not in EDITS:
            alone = [i for i in alone if watch_store.shows(pid, i)]
    return [r[0] for r in rows if r[1] or r[0] in alone]


def brought(db, pid, iid):
    """(whats-new 4) Who brought import iid of pid, by new_imports' own rule: the accounts it is no news to (who typed it
    in, who started or saved its job; the profile's viewers, when all it brought is cycle records), a set; None when it's news to no one (not pid's, the setup build's rebuild, an
    import of nothing). notify.imported tells everyone else who wants it."""
    from . import watch_store
    r = db.execute(
        """SELECT i.created_by, i.origin, EXISTS(SELECT 1 FROM events WHERE import_id=i.id) OR EXISTS(SELECT 1 FROM series WHERE import_id=i.id)
                  OR EXISTS(SELECT 1 FROM documents d WHERE d.profile_id=i.profile_id AND d.import_id=i.id) AS rows
           FROM imports i WHERE i.id=? AND i.profile_id=?""", (iid, pid)).fetchone()
    if r is None or r["origin"] == "build" or not (r["rows"] or watch_store.has_import(pid, iid)):
        return None
    by = {r["created_by"]} - {None}
    for j in db.execute("SELECT created_by, confirmed_by FROM jobs WHERE profile_id=? AND import_id=?", (pid, iid)):
        by |= {j[0], j[1]} - {None}
    if not r["rows"] and not watch_store.shows(pid, iid):
        by |= {m[0] for m in db.execute("SELECT user_id, role FROM memberships WHERE profile_id=?", (pid,)) if m[1] not in EDITS}
    return by


def mark(db, uid, pid, upto):
    """Done: the account had been shown pid's imports up to id upto. The marker moves there, never back (a page loaded
    earlier sends an older one) and never past the profile's own newest import (a higher id, as another profile's
    can be, marks all there is as seen: send the one shown for this profile); made when there's none. Not logged: it records
    what one person looked at, not a change to the profile."""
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
    series, a result on no lab day (every copy unlisted, #950: one copy on a lab day puts it there, as summary._series
    has it), one dated ahead, and one an older import has too: a "Same result" link already left the newer out
    (crossmatch.apply); a copy not linked, which the page shows once (crossmatch.copies), is listed from the oldest
    import that has it, and once where that import holds it twice (under two panels, or a row repeated), as
    summary._series makes them one. A result given in words is listed where its own report flags it, "words" True
    (#1236, crossmatch.word_flags), by the same rules. rcfg: ranges.config()."""
    from . import ranges, summary as vs
    after = (today + timedelta(days=1)).isoformat()
    oldest, on_day, mine, worded, ahead = {}, set(), [], {}, 0
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not s["name"] or s.get("watch") \
                or not isinstance(s.get("imp"), int):
            continue
        name, unit, imp, test = s["name"], s.get("unit") or "", s["imp"], units.test_of(s)   # (#1648) a range is its test's
        new = ids is None or imp in ids
        if new:
            ahead += _ahead(s, after)
        pts, judged = [vs._pt(raw) for raw in s.get("pts") or []], False
        if (j := _join(s)):
            moved = [vs.convert(vs._judged(p, test, unit, rcfg), unit, j[0], j[1], 0.0) for p in pts]
            if all(q is not None for q in moved):
                pts, unit, judged = moved, j[0], True
        apart = s.get("apart") if isinstance(s.get("apart"), dict) else {}
        unlisted = s.get("unlisted") if isinstance(s.get("unlisted"), dict) else {}
        for n, p in enumerate(pts):
            if not p["d"]:
                continue
            key = (name, unit, p["t"], p["v"], p["text"], p["lo"], p["hi"], p["flag"], p["edge"], apart.get(str(n)))   # _series' copy key
            oldest[key] = min(oldest.get(key, imp), imp)
            if not unlisted.get(str(n)):
                on_day.add(key)   # (#950) on a lab day while any copy is, as summary._series puts its copies together
            if new and p["d"] <= after:
                mine.append((key, imp, name, unit, p, judged, test))
        for n, x in enumerate(s.get("txt") or []):   # (#1236) a result given in words, where its own report flags it
            text = " ".join(str(x[1] or "").split()) if isinstance(x, (list, tuple)) and len(x) >= 2 else ""
            if not text or not (day := vs._day(x[0])):
                continue
            key, (f, rng) = ("words", name, x[0], text), vs.text_flag(s, n)
            oldest[key] = min(oldest.get(key, imp), imp)
            if not unlisted.get("t" + str(n)):
                on_day.add(key)
            if f in FLAGS and day <= after:
                worded.setdefault(key, {"series": name, "unit": "", "t": x[0], "day": day, "value": text, "v": None, "flag": f, "lo": None, "hi": None,
                                        "edge": "", "range": rng, "source": ranges.REPORT, "words": True})
    # (each from the oldest import that has it, whichever's report flags it)
    out, taken = [{**e, "imp": oldest[key]} for key, e in worded.items() if key in on_day and (ids is None or oldest[key] in ids)], set()
    for key, imp, name, unit, p, judged, test in mine:
        if oldest[key] != imp or key in taken or key not in on_day:
            continue   # an older import has it, or this one twice (two panels, a row repeated): the page shows it once;
            # or every copy's lab event was hidden by hand: on no lab day
        taken.add(key)
        q = p if judged else vs._judged(p, test, unit, rcfg)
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


FLAGGED_MOST = 50   # (design §5) flagged results listed, newest day first; flagged_more counts the rest
IMPORTS_MOST = 20   # imports listed, newest first; imports_more counts the rest
NO_IMPORT = "No such import. It may have been undone already."   # (history.py's words)
BY = {"sync": "a connected source", "build": "the setup build", "dataset": "the command line"}   # no account brought it
GONE = "a removed account"
NOT_COUNTED = ("lab", "labitem")   # a lab draw and its items: counted as their results (history._counts)


def _empty():
    return {"imports": [], "imports_more": 0, "counts": {"results": 0, "kinds": {}}, "range": None,
            "flagged": [], "flagged_more": 0, "dated_ahead": 0}


def _rows(db, pid, ids):
    """{import id: {"at", "origin", "format", "by", "label", "documents"}} of pid's imports among ids; "by" as Import
    history says who (history._entry), in BY's words where no account did; "label" its note's, as history takes it
    first for a connection's import or one typed in ("Attachment from …, fetched"), else None; "documents" how many
    documents it brought (a fetched attachment brings one and no record)."""
    from . import records
    docs = dict(db.execute("""SELECT import_id, COUNT(*) FROM documents WHERE profile_id=?
                              AND import_id IN (SELECT value FROM json_each(?)) GROUP BY import_id""",
                           (pid, json.dumps(sorted(ids)))).fetchall())
    rows = db.execute(
        """SELECT i.id, i.at, i.origin, i.format, i.note, u.username AS typed,
                  (SELECT j.id FROM jobs j WHERE j.profile_id=i.profile_id AND j.import_id=i.id ORDER BY j.id LIMIT 1) AS job,
                  (SELECT ju.username FROM jobs j LEFT JOIN users ju ON ju.id=j.created_by
                   WHERE j.profile_id=i.profile_id AND j.import_id=i.id ORDER BY j.id LIMIT 1) AS job_by
           FROM imports i LEFT JOIN users u ON u.id=i.created_by
           WHERE i.profile_id=? AND i.id IN (SELECT value FROM json_each(?))""", (pid, json.dumps(sorted(ids)))).fetchall()
    out = {}
    for r in rows:
        if r["job"] is not None and (r["job_by"] or r["origin"] != "sync"):
            by = r["job_by"] or GONE
        elif r["origin"] == "manual":
            by = r["typed"]   # None once the account is removed, as history says
        else:
            by = BY.get(r["origin"], BY["dataset"])
        note = records._dec(r["note"]) if r["note"] and r["origin"] in ("sync", "manual") else None   # (as history reads it)
        out[r["id"]] = {"at": r["at"], "origin": r["origin"], "format": r["format"], "by": by,
                        "label": note.get("label") if isinstance(note, dict) else None, "documents": docs.get(r["id"], 0)}
    return out


def _brought(data, ids, today):
    """{import id: {"kinds": Counter, "results": n, "days": [...]}}: the events the page lists, by kind (lab draws and
    their items counted as results), every lab and text result, and the days of both up to today + 1 day."""
    from . import summary as vs
    after = (today + timedelta(days=1)).isoformat()
    out = {i: {"kinds": collections.Counter(), "results": 0, "days": []} for i in ids}
    for e in data.get("events") or []:
        if isinstance(e, dict) and isinstance(e.get("imp"), int) and e["imp"] in out and not e.get("hidden"):
            b = out[e["imp"]]
            if e.get("k") not in NOT_COUNTED:
                b["kinds"][str(e.get("k") or "other")] += 1
            if (d := vs._day(e.get("t"))) and d <= after:
                b["days"].append(d)
    for s in data.get("labs") or []:
        if isinstance(s, dict) and isinstance(s.get("imp"), int) and s["imp"] in out and not s.get("watch"):
            b = out[s["imp"]]
            for x in (s.get("pts") or []) + (s.get("txt") or []):
                if isinstance(x, (list, tuple)) and x:
                    b["results"] += 1
                    if (d := vs._day(x[0])) and d <= after:
                        b["days"].append(d)
    return out


def _span(days):
    return {"from": min(days), "to": max(days)} if days else None


def summary(db, pid, uid, ids, today):
    """What pid's imports ids brought, for uid (a range from Settings is the person's): {"imports": [{"id", "label",
    "name", "at", "origin", "by", "counts", "range"}] newest first, "imports_more", "counts", "range", "flagged",
    "flagged_more", "dated_ahead"}. counts: {"results", "kinds", and where there are any "documents" and the phone's
    and watch's}. From the kept records (records.served); none read for no ids."""
    if not ids:
        return _empty()
    from . import ranges, records, settings, watch_store
    body = records.served(db, pid)
    data = json.loads(body) if body else {}
    rcfg = ranges.config(settings.merged(db, pid, uid))
    rows = _rows(db, pid, ids)
    got = _brought(data, set(rows), today)
    known = data.get("imports") if isinstance(data.get("imports"), dict) else {}
    imports, total, kinds, days = [], {"results": 0}, collections.Counter(), []
    for iid in sorted(rows, reverse=True):
        r, b, info = rows[iid], got[iid], known.get(str(iid)) or {}
        extra = {**({"documents": r["documents"]} if r["documents"] else {}), **watch_store.import_counts(pid, iid)}
        total["results"] += b["results"]
        kinds.update(b["kinds"])
        for k, n in extra.items():
            total[k] = total.get(k, 0) + n
        days += b["days"]
        # (whats-new 2) its at on the page's clock, as since's (#1751)
        imports.append({"id": iid, "label": r["label"] or info.get("label") or records.source_label(r["origin"], r["format"]),
                        "name": info.get("name"), "at": clock.shown(r["at"]), "origin": r["origin"], "by": r["by"],
                        "counts": {"results": b["results"], "kinds": dict(sorted(b["kinds"].items())), **extra},
                        "range": _span(b["days"])})
    flags, ahead = flagged(data, rcfg, set(rows), today)
    return {"imports": imports[:IMPORTS_MOST], "imports_more": max(0, len(imports) - IMPORTS_MOST),
            "counts": {**total, "kinds": dict(sorted(kinds.items()))}, "range": _span(days),
            "flagged": flags[:FLAGGED_MOST], "flagged_more": max(0, len(flags) - FLAGGED_MOST), "dated_ahead": ahead}


def news(db, uid, pid, today):
    """GET …/news: {"since": {"import", "at"} or None, **summary(the imports new to uid)}; read from one state."""
    from . import records
    with records._snapshot(db):
        m = marker(db, uid, pid)
        if m is None:
            return {"since": None, **_empty()}
        return {"since": {"import": m["import"], "at": clock.shown(m["at"])},   # (#1751: on the page's clock)
                **summary(db, pid, uid, new_imports(db, uid, pid), today)}


def of_import(db, uid, pid, iid, today):
    """GET …/news/import/{iid}: summary() of one import of pid, or None (not pid's, or undone)."""
    from . import records
    with records._snapshot(db):
        if not db.execute("SELECT 1 FROM imports WHERE id=? AND profile_id=?", (iid, pid)).fetchone():
            return None
        return summary(db, pid, uid, [iid], today)


# ---------------------------------------------------------------- the count, kept (Household, the Overview badge)
# Putting the records together for a profile with news decrypts all of them: kept here, in memory, per profile, the
# flagged results of each import, until the records change. Its day and range settings are each person's (their time
# zone, their merged settings), so a few of those are kept for the records as they are: members whose days differ
# don't each put them together again in turn. Never in records' 4-profile cache (as household's digest): a count
# mustn't push out the profile someone has open.
_kept, _lock = {}, threading.Lock()   # {pid: {(records_rev, created, day, range settings): {import id: flagged}}}
KEPT_PER_PROFILE = 4   # days and range settings kept per profile; the least recently used goes first


def _flagged_per_import(db, pid, uid, today, held=None):
    from . import ranges, records, settings
    r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
    rcfg = ranges.config(settings.merged(db, pid, uid))
    key = (r["records_rev"], r["created"], today.isoformat(), json.dumps(rcfg, sort_keys=True))
    with _lock:
        hit = (_kept.get(pid) or {}).get(key)
        if hit is not None:
            _kept[pid][key] = _kept[pid].pop(key)   # most recently used last
            return hit
    if held and held.get("key") == key[:2]:
        data = held["data"]
    else:
        body = records.cached_body(pid, key[:2])
        data = json.loads(body) if body else (records.assemble(db, pid) or {})
        if held is not None:
            held.update(key=key[:2], data=data)   # (#1671) for the count of what's waiting to read too
    per = dict(collections.Counter(e["imp"] for e in flagged(data, rcfg, None, today)[0]))
    with _lock:
        kept = {k: v for k, v in (_kept.get(pid) or {}).items() if k[:2] == key[:2]}   # the records as they are now only
        kept[key] = per
        while len(kept) > KEPT_PER_PROFILE:
            kept.pop(next(iter(kept)))
        _kept[pid] = kept
    return per


def count(db, uid, pid, today, held=None):
    """{"imports": n, "results_flagged": n} new to uid on pid (Household's news line, whats-new's badge); nothing read
    from the records when nothing is new. held: the records household.digest put together just now, if it did ({"key",
    "data"}): used while they're as they were then, rather than put together a second time."""
    from . import records
    with records._snapshot(db):
        ids = new_imports(db, uid, pid)
        if not ids:
            return {"imports": 0, "results_flagged": 0}
        per = _flagged_per_import(db, pid, uid, today, held)
        return {"imports": len(ids), "results_flagged": sum(per.get(i, 0) for i in ids)}


def forget(pid=None):
    """Drop what's kept for a profile (records.forget calls it), or for all."""
    with _lock:
        if pid is None:
            _kept.clear()
        else:
            _kept.pop(pid, None)
