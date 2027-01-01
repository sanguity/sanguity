"""Corrections made in the app (issue #33): hide an event, rename it, fix its date, say a "stay" wasn't a hospital
stay, or merge two events into one. Stored in the edits table (schema version 15, see db.py) and applied to the
records each time they are put together (records._assemble calls apply()).

An edit belongs to the profile, never to an import: undoing or replacing an import, or a rebuild of the setup
build, leaves it in place (but for one an uploaded export brought, undone with it: brought.py). It finds its event again by the event's key, never by its id (a re-import gives every
event a new id):

  - an importer's source key ("fhir:Observation/abc", see docs/importers.md, "Source keys"), when the event has one;
  - otherwise a content key, "build:h:" + a hash of the kind, the start time to the minute and the title. The setup
    build (build.py) and data.json files from before source keys give no keys, and are re-imported as they are, so
    the same event gets the same content key every time;
  - "build:d:" + the same hash with the day instead of the minute: only the corrections.json migration makes these,
    because a corrections.json entry names a day, not a time.

Edits made in the app always use the first two. When a rebuild gives a build event a new title (a new build.py
reads its source differently), follow_rebuild() moves its edits to it, matched by kind and start time.
A lab event's key is its day's or its report's ("fhir:labitem:2025-03-04"), shared by every import's lab event of it
(an upload's, each pull's, another source's file of that day), and a lab day's by every lab day of its date. So an edit
of either also keeps what it holds (holds(): a lab event's rows, each by its own record, else its test; a lab day's,
those of the lab events it lists), and finds only the one holding them (#937): hiding the ALT's lab event hides it
alone, not the upload's of that day too.
An edit whose event is gone (the import was undone, or the event
changed in the source) stays stored, unapplied, and is listed as not found until its event comes back or someone
removes the edit.

How each action changes the records:
  hide      the event is left out, with its row on the Costs tab and its place in any lab day's list. A lab day hidden
            takes the lab events it lists with it, and one all of whose lab events are hidden goes too (#950); their
            results stay in Labs, charts, share links and summaries, on no lab day (crossmatch.unlisted), and the
            drawer's Hide says so
  rename    a new title
  date      a new start time; an end moves with it, so the event lasts as long as before. A lab day's or a lab event's
            moves its own results with it, whatever is hidden (drawdates.py)
  not_stay  a "stay" becomes a "visit" with no end (so it no longer shades the charts as a hospital stay); its detail
            reads as a visit's
  kind      the event moves to another category (#237): only between the kinds in MOVABLE, whose details are
            free-form; its detail stays as it is, but for encounters.tidy()'s note that it wasn't a visit
  merge     two events become one. The first (the target) keeps everything it has: kind, title, time, its own detail.
            The second's detail fills in only the fields the first lacks, as its Costs row does the first's (one
            row, counted once, #924; the second's becomes the first's where it has none), its place in a lab day
            moves to the first, an abnormal flag on either marks the result, and the drawer lists what was merged
            in, with the import it came from (details.merged[].imp), so both sources show. Two lab days merged list
            both days' lab events (#915), titled for them. A lab event merged into another gives it its rows too
            (#972), each saying the import and time of the lab event it came in (details' ROWS_FROM), where its
            result finds it (crossmatch._rows, drawer.js rowPoint); the event says those lab events (FOLDED, with
            the series their rows' results are in, records._row_series), so its lab day's badge counts their results
            (util-app.js labDraws); it's listed by its own lab day alone, and a lab day left listing nothing goes. Then
            the second is left out. Only kinds that can be one (#1023, mergeable()): a lab day with a lab day, a lab
            event with a lab event, never either with another kind; one made before that isn't applied. Two that would take
            a document out of Documents (loses_file()) aren't merged, but for two copies of one file; one made before that
            stays, its entry saying so ("hides")

Edits apply in the order they were made, merges last, so a merged event's own corrections are made first. One edit
may match several events (two keyless events with the same kind, minute and title): it applies to each, except a
merge, which takes the first of each side.

Similar entries (#237): a rename or a change of category can be made to the open event and, at once, to others that
look the same (similar(): the same source, kind and title as the page shows them). Each gets its own edit, all with
one "batch" id in their value, and undoing any of them undoes the batch. A change of category can also be kept for
new imports: a rule (action "kind_rule", its key "rule:" + a hash of the source, kind and title) moves every entry
from that source with that kind and title as the page shows them, now and in later imports, except one moved on its
own. A source is an import's origin and format ("connection:3|fhir", "upload|epic-mychart"): the same portal synced
again, or the next export uploaded, is the same source.
"""
import functools, hashlib, json, os, re, secrets, zoneinfo
from datetime import date, datetime, timedelta

from . import config, crypto, db as dbm, encounters, kinds as field_kinds, security as sec
from .importers import common

ACTIONS = ("hide", "rename", "date", "not_stay", "merge", "kind", "result_day")
EDITED_DAY = "editedDay"   # sparse map on a series: {str(idx) / "t"+str(idx): {"id", "was", "t"}} for result_day edits (was, t: its day and time as imported)
ON_DRAW = "onDraw"   # and one of the lab day each result is on, by its index as above, where a fixed date put two on one day; 0: hidden (drawdates.py)
DAYS_MOST, MINS_MOST = 4_000_000, 24 * 60   # how far a result_day edit may move a result, in days and the minutes of a clock change
SYNTH_BASE = 1_000_000_000   # synthetic split-out labitem/labday ids (disjoint from real ids, journal <0, cycle 5e8, watch >2e9)
KEPT = ("was", "by", "tz", "only", "first")   # of an edit's value, what its entry in the records says apart or not at all
UNLISTED = "_unlisted"   # (#950) apply()'s lab events hidden, for records._assemble to pop (never served)
FILES = "_fileRecords"   # the records holding a file as imported, in id order, [(event, file's address)], when one of
                         # them is hidden or merged away: a document's catalogue stays its first's (doccat.annotate, which pops it)
HIDDEN = "_hiddenKeys"   # (#1905) apply()'s events hidden by hand: the keys a mark finds each by (marked_keys), for
                         # doccat._links to pop (never served): a link to one is "hidden", not gone
RULE = "kind_rule"   # not made with add(): add_batch()
LAB_KINDS = ("lab", "labitem")
# the kinds an entry can move between (#237): their details are free-form, so any of them reads as any other
MOVABLE = ("visit", "contact", "procedure", "imaging", "study", "message", "appt_msg", "auto_msg", "letter", "document")
SIMILAR_MAX = 2000
CONTENT, DAY = "build:h:", "build:d:"
MIGRATED = "corrections_migrated"     # meta: when corrections.json was loaded into edits
TITLE_MAX = 300
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?)?$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CLOCK = re.compile(r"^.{10}[T ]([01]\d|2[0-3]):[0-5]\d", re.I)   # a time with an hour and a minute
_OFFSET = re.compile(r"T\d{2}:\d{2}.*(Z|[+-]\d{2}:?\d{2})$", re.I)   # a time with its offset (as dates.js zParse reads one)


def valid_day(day):
    """Validate a YYYY-MM-DD real calendar date string, or raise EditError."""
    s = str(day or "").strip()
    if not _DAY.match(s):
        raise EditError("Give the date as YYYY-MM-DD.")
    try:
        date.fromisoformat(s)
    except ValueError:
        raise EditError("That date doesn't exist.") from None
    return s


def _move_day(t, day):
    """Replace the YYYY-MM-DD prefix of t with day, keeping any time-of-day/offset suffix."""
    s = str(t or "")
    return day + s[10:] if len(s) >= 10 else day


def shifted(t, days, mins=0):
    """The ISO time (or bare day) t moved by whole days, its time of day and offset kept as written; mins, those of a
    clock change (dates.js dayShift), move its clock too, where it has one to read: a bare day moves by the days alone.
    ValueError or OverflowError where there's no such day."""
    s, by = str(t or ""), timedelta(days=days)
    day = date.fromisoformat(s[:10])
    if not mins or not _CLOCK.match(s):
        return (day + by).isoformat() + s[10:]
    at = datetime.fromisoformat(s[:16]) + by + timedelta(minutes=mins)
    return at.date().isoformat() + s[10] + at.strftime("%H:%M") + s[16:]


def day_shift(t, day, days=None, mins=None):
    """(days, minutes) a result imported with the time t moves to be on day. A time with an offset shows on its viewer's
    day, which may be the one beside the day it's written with (03:00Z is the evening before in New York), so the page
    says how far (dates.js dayShift); without that, and for a time without an offset, whose day is the one written for
    everyone, from the day written to day. EditError where it can't be, or isn't about day."""
    try:
        if days is None or not _OFFSET.search(str(t)):
            return (date.fromisoformat(day) - date.fromisoformat(str(t)[:10])).days, 0
        mins = mins or 0
        # a day shown is at most the 26 hours between two zones from the one written
        if abs(days) <= DAYS_MOST and abs(mins) <= MINS_MOST \
                and abs((date.fromisoformat(shifted(t, days, mins)[:10]) - date.fromisoformat(day)).days) <= 2:
            return days, mins
    except (ValueError, OverflowError):
        pass
    raise EditError("This result's date can't be changed to that.")


def moved_by(t, to):
    """(days, minutes) from the time t to the time to, the same but for its day and its clock (as shifted() moves one)."""
    days = (date.fromisoformat(to[:10]) - date.fromisoformat(t[:10])).days
    if t[10:16] == to[10:16]:
        return days, 0
    off = datetime.fromisoformat(to[:16]) - datetime.fromisoformat(shifted(t, days)[:16])
    return days, int(off.total_seconds() // 60)


def result_shift(value):
    """(days, minutes) of a result_day edit's value, or EditError."""
    valid_day(value.get("day"))
    days, mins = value.get("days"), value.get("mins", 0)
    if type(days) is not int or type(mins) is not int or abs(days) > DAYS_MOST or abs(mins) > MINS_MOST:
        raise EditError("How far to move the result isn't a number of days.")
    return days, mins


# ---------------------------------------------------------------- keys

def _h(*fields):
    """As docs/importers.md has importers hash records with no id of their own."""
    return hashlib.sha256("\x1f".join(str(f).strip().lower() for f in fields).encode("utf-8")).hexdigest()[:16]


def content_key(kind, t, title):
    return CONTENT + _h(kind, str(t or "")[:16], title)


def day_key(kind, day, title):
    return DAY + _h(kind, str(day or "")[:10], title)


IDENT = "_keys"   # (#1190) an assembled event's keys as imported, given before anything changes it (records._assemble), never served


def keys_of(e):
    """The keys an event answers to, as it was imported (before any edit): its source key, or its content keys. Its
    kind and title as imported, before encounters.tidy() changed them ("orig"). (#1190) An event of the records as
    they're put together answers by the keys it had as stored (IDENT), so what finds it by key (its corrections, a
    key-document mark, a claim's HSA/FSA tag or a bill's link) still does once a correction renamed it, re-dated it
    or moved it to another kind."""
    ident = e.get(IDENT)
    if isinstance(ident, list) and ident:
        return list(ident)
    k = e.get("key")
    if isinstance(k, str) and k.strip():
        return [k]
    o = e.get("orig") if isinstance(e.get("orig"), dict) else {}
    kind, title = o.get("k", e.get("k")), o.get("title", e.get("title"))
    return [content_key(kind, e.get("t"), title), day_key(kind, e.get("t"), title)]


def key_of(e):
    """The key an edit made in the app stores for this event."""
    return keys_of(e)[0]


def marked_keys(e):
    """The keys a mark of the profile's finds event e by (Costs' HSA/FSA tags and links, key documents): keys_of's,
    and for an event with no source key its content key as shown, which Costs' marks were made under before #1190."""
    keys = keys_of(e)
    if not (isinstance(e.get("key"), str) and e["key"].strip()):
        shown = content_key(e.get("k"), e.get("t"), e.get("title"))
        if shown not in keys:
            keys.append(shown)
    return keys


def event_key(db, pid, eid):
    """key_of the profile's event eid as stored (as imported): what a mark of it is kept under. Raises EditError when
    the profile has no such event."""
    return key_of(_event(db, pid, eid))


def _rows_held(d):
    if not (isinstance(d, dict) and isinstance(d.get("rows"), list)):
        return set()
    keys = d.get("keys") if isinstance(d.get("keys"), list) else []
    out = set()
    for j, r in enumerate(d["rows"]):
        k = keys[j] if j < len(keys) else None
        if isinstance(k, str) and k.strip():
            out.add(k)
        elif isinstance(r, list) and r and isinstance(r[0], str) and r[0].strip():
            out.add("test:" + " ".join(r[0].split()).casefold())
    return out


def holds(kind, detail, detail_of):
    """What an event holds, by which an edit of it finds this one of the events that share its key (#937): a lab
    event's rows, each by its own record (its details' "keys": the Observation it is) or else its test's name; a lab
    day's, those of the lab events it lists (detail_of(id): a listed event's details). Empty for any other kind."""
    if kind == "labitem":
        return _rows_held(detail)
    if kind == "lab" and isinstance(detail, dict) and isinstance(detail.get("ids"), list):
        return set().union(*(_rows_held(detail_of(i)) for i in detail["ids"] if isinstance(i, int)))
    return set()


def _held(value, field="holds"):
    """What an edit keeps of what its event held, or None (an edit of any other kind, or made before #937)."""
    h = value.get(field) if isinstance(value, dict) else None
    return ({x for x in h if isinstance(x, str)} or None) if isinstance(h, list) else None


def mergeable(a, b):
    """(#1023) Whether events of kinds a and b can be merged into one: a lab day with a lab day (#915), a lab event with
    a lab event (#972), never either with another kind, which left results with no row (a lab event into a lab day or
    a visit), lab events listed by no lab day (a lab day into a lab event), or a lab day's badge counting what its
    drawer doesn't show; any two other kinds, as before. The drawer's Merge with… offers these alone."""
    return a == b if a in LAB_KINDS or b in LAB_KINDS else True


def loses_file(db, pid, a, b, work_out=False):
    """Whether an event with details a, one with details b merged into it, would no longer show the file b holds: it has
    another of its own, not the same bytes (documents.sha; work_out: worked out and kept for those that have none yet), or
    details of another type (a visit's), which show none."""
    if not (isinstance(b, dict) and b.get("type") == "file" and b.get("url")):
        return False
    a = a if isinstance(a, dict) else {}
    if (a.get("type") or "file") != "file":
        return True
    if not a.get("url") or a["url"] == b["url"]:
        return False
    from . import doc_sha, documents, profiles
    shas = []
    for m in (documents.DOC_URL.search(str(x["url"])) for x in (a, b)):
        r = m and db.execute("SELECT sha, path FROM documents WHERE id=? AND profile_id=?", (m.group(1), pid)).fetchone()
        sha = r and r["sha"]
        if r and work_out and sha is None and (sha := doc_sha.of_file(db, profiles.document_path(db, pid, r["path"]))):
            db.execute("UPDATE documents SET sha=? WHERE id=? AND sha IS NULL", (sha, m.group(1)))   # (or the merge says it hides one)
        shas.append(sha)
    return not shas[0] or shas[0] != shas[1]


def target_hash(key):
    """A keyed hash of an event's key, so the table can be searched by it without holding the key in the clear."""
    return sec.pepper_mac(b"sanguity edit target\x00" + key.encode("utf-8")).hex()[:32]


# ---------------------------------------------------------------- applying

def _enc(obj):
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _dec(text):
    return None if text is None else json.loads(crypto.dec(text))


def _rows(db, pid):
    return db.execute("""SELECT e.id, e.target_key, e.action, e.other_key, e.value, e.at, e.created_by, u.username
                         FROM edits e LEFT JOIN users u ON u.id = e.created_by
                         WHERE e.profile_id=? ORDER BY e.id""", (pid,)).fetchall()


def _parse(t):
    try:
        return datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _span(start, end):
    """end - start, or None. (#1190) One with a UTC offset and one without (a FHIR stay with no discharge time, its end
    the day's 23:59; a date-only end) are taken as they read, both offsets left off, rather than failing."""
    if not (start and end):
        return None
    if (start.tzinfo is None) != (end.tzinfo is None):
        start, end = start.replace(tzinfo=None), end.replace(tzinfo=None)
    return end - start


def _moved(e, t):
    """The event at a new start time, its end (if any) as far after it as before; an end that can't be worked out
    from its start is left as it was. Never raises for what an import stored (#1190)."""
    span, new = _span(_parse(e.get("t")), _parse(e.get("end")) if e.get("end") else None), _parse(t)
    end = e.get("end")
    if end and span is not None and new:
        try:
            end = (new.replace(tzinfo=None) + span).isoformat(timespec="seconds")
        except OverflowError:
            pass
    e["t"] = t
    if e.get("end"):
        e["end"] = end


def _zone(r, value, zone_of):
    """The time zone a lab day's or lab event's date was typed in: the one kept with it, else of the person who typed it
    (zone_of: their id -> it); None: the server's."""
    if isinstance(name := value.get("tz"), str):
        try:
            return zoneinfo.ZoneInfo(name)
        except (KeyError, ValueError, OSError):   # (an export's: a name this system doesn't have, or none)
            pass
    return zone_of(r["created_by"])


def _was(e):
    return {"k": e.get("k"), "t": e.get("t"), "title": e.get("title")}


def source_of(imp):
    """The source an import came from, for similar entries and rules: its origin and format."""
    return f"{imp.get('origin') or ''}|{imp.get('format') or ''}"


def _pick_rows(candidates, s, p, details, ev_by_id):
    """Of the drawer rows [(labitem id, row index)] that may show point p of series s, those that do, where its unit or
    its time tells them apart."""
    if len(candidates) <= 1:
        return candidates
    # Disambiguate same-name same-value rows with different units (e.g. unitless vs "pts")
    want_u = common.unit_key(s.get("unit"))
    by_u = [(eid, ridx) for eid, ridx in candidates
            if isinstance(r := (details.get(str(eid)) or {}).get("rows", [None])[ridx], list)
            and common.unit_key(r[2] if len(r) > 2 else "") == want_u]
    if by_u:
        candidates = by_u
    if len(candidates) <= 1:
        return candidates
    # Disambiguate duplicate-value draws on the same day at different times using labitem timestamp
    pt_t = str(p[0] or "")
    for width in (len(pt_t), 16):
        if width >= 16:
            by_t = [(eid, ridx) for eid, ridx in candidates
                    if str(ev_by_id.get(eid, {}).get("t") or "")[:width] == pt_t[:width]]
            if by_t:
                return by_t
    return candidates


def _apply_result_days(rd_rows, events, details, labs, days, split):
    """Apply result_day edits to labs, events and details before normal event edits, merges, crossmatch and lab days.
    Moves each matching point by its edit's days (shifted: its time of day kept) and moves its drawer row into a labitem/lab day
    on the target day (updating in place when all rows of a labitem/lab day move together, splitting otherwise).
    split: filled with {a labitem made here: the one its rows were in}. Returns (listed_entries, changed_any_event_time)."""
    from . import crossmatch
    rd_map = {}   # original point_key -> (row, value)
    bad = []
    for r, value in rd_rows:
        try:
            key = crypto.dec(r["target_key"])
            by = result_shift(value)
        except (EditError, TypeError, ValueError, KeyError):
            bad.append((r, value))
            continue
        rd_map[key] = (r, value, by)
    if not rd_map:
        return [_rd_entry(r, value, [], False) for r, value in bad], False

    # A same_results link or "not the same" holds through a move: crossmatch.py keys a moved result by the time it was
    # imported with (EDITED_DAY's "t", result_key), and moves EDITED_DAY's indexes when it leaves a linked point out.
    # Match points in labs against original point_keys and move them
    point_moves = []   # (series_dict, orig_p, to, edit_id); to: (its new day as written, its edit's (days, minutes))

    def moved_to(t, to):   # the time of the event a result is in, moved as far as it, onto its day as written
        try:
            return _move_day(shifted(t, *to[1]), to[0])
        except (ValueError, OverflowError):   # (an event whose own time isn't one: on the day alone)
            return _move_day(t, to[0])

    matched_edits = {}   # edit_id -> (r, value)
    edit_events = {}   # edit_id -> list of event ids (lab day first)

    for s in labs:
        if not isinstance(s, dict) or s.get("watch"):
            continue
        changed_fields = set()
        marks_add = {}
        for field in ("pts", "txt"):
            items = s.get(field)
            if not isinstance(items, list) or not items:
                continue
            prefix = "" if field == "pts" else "t"
            old_marks = s.get(EDITED_DAY) if isinstance(s.get(EDITED_DAY), dict) else {}
            pairs = []
            field_changed = False
            for idx, p in enumerate(items):
                existing_mark = old_marks.get(prefix + str(idx))
                if isinstance(p, list) and p and (hit := rd_map.get(crossmatch.point_key(s, p))) is not None:
                    r, value, by = hit
                    orig_t = str(p[0])
                    try:
                        new_t = shifted(orig_t, *by)
                    except (ValueError, OverflowError):   # no such day: the edit is listed as not found
                        pairs.append((p, existing_mark))
                        continue
                    point_moves.append((s, p, (new_t[:10], by), r["id"]))
                    matched_edits[r["id"]] = (r, value)
                    edit_events.setdefault(r["id"], [])
                    moved_p = [new_t, *p[1:]]
                    mark = {"id": r["id"], "was": orig_t[:10], "t": orig_t}
                    pairs.append((moved_p, mark))
                    field_changed = True
                else:
                    pairs.append((p, existing_mark))
            if field_changed:
                pairs.sort(key=lambda x: str(x[0][0]) if isinstance(x[0], list) and x[0] else "")
                s[field] = [x[0] for x in pairs]
                for n, (_, m) in enumerate(pairs):
                    if m is not None:
                        marks_add[prefix + str(n)] = m
                changed_fields.add(field)
        if changed_fields:
            drop_txt = "txt" in changed_fields
            drop_pts = "pts" in changed_fields
            kept = {k: v for k, v in (s.get(EDITED_DAY) or {}).items()
                    if (k.startswith("t") and not drop_txt) or (not k.startswith("t") and not drop_pts)}
            s[EDITED_DAY] = {**kept, **marks_add}

    if not point_moves:
        return [_rd_entry(r, value, [], False) for r, value in rd_rows], False

    # Move drawer rows in labitem and lab day events
    ev_by_id = {e["id"]: e for e in events if isinstance(e, dict) and "id" in e}
    used_ids = set(ev_by_id)
    any_moved = False

    def fresh_id(base):
        nid = base
        while nid in used_ids:
            nid += 2
        used_ids.add(nid)
        return nid

    def _abn(rows_list):
        return sum(1 for row in rows_list if isinstance(row, list) and len(row) > 4 and row[4])

    def _slice_detail(d, idxs):
        rows_list = d.get("rows") or []
        sub_rows = [rows_list[i] for i in idxs]
        out_d = {k: v for k, v in d.items() if k not in ("rows", "keys", ROWS_FROM, "fixed", "series")}
        out_d["rows"] = sub_rows
        for f in ("keys", ROWS_FROM):
            if isinstance(d.get(f), list) and len(d[f]) == len(rows_list):
                out_d[f] = [d[f][i] for i in idxs]
        if isinstance(d.get("fixed"), dict):
            names = {row[0] for row in sub_rows if isinstance(row, list) and row}
            f_sub = {k: v for k, v in d["fixed"].items() if k in names}
            if f_sub:
                out_d["fixed"] = f_sub
        return out_d

    # Map labitem -> parent lab day event id and index lab days by (imp, day)
    parent = {}
    labdays_by = {}   # (imp, day) -> [lab day event]
    for e in events:
        if e.get("k") == "lab":
            d = details.get(str(e["id"]))
            labdays_by.setdefault((e.get("imp"), str(e.get("t") or "")[:10]), []).append(e)
            if isinstance(d, dict) and isinstance(d.get("ids"), list):
                for cid in d["ids"]:
                    parent.setdefault(cid, e["id"])

    # Build row lookup from un-moved events/details
    lab_rows = crossmatch._rows({"events": events, "details": details})
    _RES_SUB = re.compile(r"^(\d+) results?$")

    def _sub_for(sub, n):
        if isinstance(sub, str) and _RES_SUB.match(sub.strip()):
            return f"{n} result{'s' if n != 1 else ''}"
        return sub

    row_moves = {}   # labitem_id -> {row_idx: (to, edit_id)}
    for s, orig_p, to, edit_id in point_moves:
        for eid, ridx in _pick_rows(crossmatch._at(lab_rows, s, orig_p), s, orig_p, details, ev_by_id):
            row_moves.setdefault(eid, {})[ridx] = (to, edit_id)

    moved_items = {}   # labitem_id -> (imp, orig_day, to, [edit_ids])
    new_items = []     # (new_item_id, imp, orig_ld_id, new_day, its time now, [edit_ids])

    for eid, rmap in list(row_moves.items()):
        e = ev_by_id.get(eid)
        d = details.get(str(eid))
        if e is None or not isinstance(d, dict) or not isinstance(d.get("rows"), list):
            continue
        rows_list = d["rows"]
        orig_day = str(e.get("t") or "")[:10]
        orig_t = str(e.get("t") or "")
        by_day, first = {}, {}   # first: new day -> its first row's "to", which the labitem goes by
        for ridx, (to, ed_id) in rmap.items():
            by_day.setdefault(to[0], []).append((ridx, ed_id))
            first.setdefault(to[0], to)
        keep = [i for i in range(len(rows_list)) if i not in rmap]

        if not keep and len(by_day) == 1:
            # All rows of this labitem move to the same target day: move in place
            new_day, pairs = next(iter(by_day.items()))
            e["t"] = moved_to(orig_t, first[new_day])
            any_moved = True
            ed_ids = sorted({ed for _, ed in pairs})
            if new_day != orig_day:
                moved_items[eid] = (e.get("imp"), orig_day, first[new_day], ed_ids)
            else:
                ld_id = parent.get(eid)
                for ed in ed_ids:
                    if ld_id is not None:
                        edit_events[ed].append(ld_id)
                    edit_events[ed].append(eid)
            continue

        # Split rows across days (some kept on orig_day, or moved to multiple days)
        day_groups = sorted(by_day.items())
        for gidx, (new_day, pairs) in enumerate(day_groups):
            idxs = sorted(r for r, _ in pairs)
            ed_ids = sorted({ed for _, ed in pairs})
            if not keep and gidx == 0:
                # Reuse original labitem for the first moved group
                new_d = _slice_detail(d, idxs)
                details[str(eid)] = new_d
                e["t"] = moved_to(orig_t, first[new_day])
                if "sub" in e:
                    e["sub"] = _sub_for(e["sub"], len(new_d["rows"]))
                abn = _abn(new_d["rows"])
                if abn:
                    e["abn"] = abn
                else:
                    e.pop("abn", None)
                any_moved = True
                if new_day != orig_day:
                    moved_items[eid] = (e.get("imp"), orig_day, first[new_day], ed_ids)
                else:
                    ld_id = parent.get(eid)
                    for ed in ed_ids:
                        if ld_id is not None:
                            edit_events[ed].append(ld_id)
                        edit_events[ed].append(eid)
            else:
                # Create a synthetic labitem event for this moved group
                nid = fresh_id(SYNTH_BASE + min(ed_ids) * 2 + 1)
                new_d = _slice_detail(d, idxs)
                new_e = {k: v for k, v in e.items() if k not in ("key", "orig", IDENT)}
                new_e["id"] = nid
                new_e["t"] = moved_to(orig_t, first[new_day])
                new_e["synthetic"] = True
                if "sub" in new_e:
                    new_e["sub"] = _sub_for(new_e["sub"], len(new_d["rows"]))
                new_e[IDENT] = [f"result_day:{nid}"]
                abn = _abn(new_d["rows"])
                if abn:
                    new_e["abn"] = abn
                else:
                    new_e.pop("abn", None)
                events.append(new_e)
                ev_by_id[nid] = new_e
                details[str(nid)] = new_d
                split[nid] = eid
                new_items.append((nid, e.get("imp"), parent.get(eid), new_day, new_e["t"], ed_ids))
                any_moved = True

        if keep:
            kept_d = _slice_detail(d, keep)
            details[str(eid)] = kept_d
            if "sub" in e:
                e["sub"] = _sub_for(e["sub"], len(kept_d["rows"]))
            abn = _abn(kept_d["rows"])
            if abn:
                e["abn"] = abn
            else:
                e.pop("abn", None)
            if (ld_id := parent.get(eid)) is not None:
                days.add(str(ld_id))

    # Update parent lab day events for moved and newly split labitems
    item_labday = {}   # labitem_id -> final lab day id
    emptied_days = set()

    def _ensure_labday(imp, new_day, t, first_edit):
        existing = labdays_by.get((imp, new_day))
        if existing:
            return existing[0]
        ld_id = fresh_id(SYNTH_BASE + first_edit * 2)
        ld_e = {"id": ld_id, "k": "lab", "imp": imp, "t": t,
                "title": common.lab_day_title(0), "sub": "", "synthetic": True, IDENT: [f"result_day_day:{ld_id}"]}
        events.append(ld_e)
        ev_by_id[ld_id] = ld_e
        details[str(ld_id)] = {"type": "labday", "ids": []}
        labdays_by.setdefault((imp, new_day), []).append(ld_e)
        return ld_e

    # Check which lab days have ALL their items moving to the exact same new_day
    old_day_targets = {}
    for eid, (imp, orig_day, to, _) in moved_items.items():
        ld_id = parent.get(eid)
        if ld_id is not None:
            old_day_targets.setdefault(ld_id, []).append((eid, to))

    moved_whole_days = {}
    for ld_id, items_list in old_day_targets.items():
        ld_e = ev_by_id.get(ld_id)
        ld_d = details.get(str(ld_id)) if ld_e else None
        if not ld_e or not isinstance(ld_d, dict) or not isinstance(ld_d.get("ids"), list):
            continue
        target_days = {to[0] for _, to in items_list}
        all_ids = [i for i in ld_d["ids"] if i in ev_by_id]
        if (len(target_days) == 1 and len(items_list) == len(all_ids)
                and not labdays_by.get((ld_e.get("imp"), next(iter(target_days))))):
            nd = next(iter(target_days))
            old_key = (ld_e.get("imp"), str(ld_e.get("t") or "")[:10])
            if old_key in labdays_by:
                labdays_by[old_key] = [x for x in labdays_by[old_key] if x["id"] != ld_id]
            ld_e["t"] = moved_to(ld_e.get("t"), items_list[0][1])
            labdays_by.setdefault((ld_e.get("imp"), nd), []).append(ld_e)
            days.add(str(ld_id))
            moved_whole_days[ld_id] = nd
            any_moved = True
            for eid, _ in items_list:
                item_labday[eid] = ld_id

    for eid, (imp, orig_day, (new_day, _), ed_ids) in moved_items.items():
        old_ld_id = parent.get(eid)
        if old_ld_id in moved_whole_days:
            target_ld_id = old_ld_id
        else:
            if old_ld_id is not None and str(old_ld_id) in details:
                old_d = details[str(old_ld_id)]
                if isinstance(old_d.get("ids"), list):
                    old_d["ids"] = [i for i in old_d["ids"] if i != eid]
                    days.add(str(old_ld_id))
                    if not old_d["ids"]:
                        emptied_days.add(old_ld_id)
            target_ld = _ensure_labday(imp, new_day, ev_by_id[eid].get("t"), min(ed_ids))
            td = details[str(target_ld["id"])]
            if eid not in td["ids"]:
                td["ids"].append(eid)
            days.add(str(target_ld["id"]))
            target_ld_id = target_ld["id"]
        item_labday[eid] = target_ld_id
        for ed in ed_ids:
            edit_events[ed].extend([target_ld_id, eid])

    for nid, imp, old_ld_id, new_day, t, ed_ids in new_items:
        target_ld = _ensure_labday(imp, new_day, t, min(ed_ids))
        td = details[str(target_ld["id"])]
        if nid not in td["ids"]:
            td["ids"].append(nid)
        days.add(str(target_ld["id"]))
        item_labday[nid] = target_ld["id"]
        for ed in ed_ids:
            edit_events[ed].extend([target_ld["id"], nid])

    emptied_days = {i for i in emptied_days if not details[str(i)]["ids"]}   # (one a result moved or kept there is in stays)
    if emptied_days:
        events[:] = [e for e in events if e["id"] not in emptied_days]
        for ld_id in emptied_days:
            details.pop(str(ld_id), None)

    out = [_rd_entry(r, value, [], False) for r, value in bad]
    bad_ids = {r["id"] for r, _ in bad}
    for r, value in rd_rows:
        if r["id"] in bad_ids:
            continue
        if r["id"] in matched_edits:
            _, mv = matched_edits[r["id"]]
            hits = list(dict.fromkeys(edit_events.get(r["id"]) or []))
            out.append(_rd_entry(r, mv, hits, True))
        else:
            out.append(_rd_entry(r, value, [], False))
    return out, any_moved


def _rd_entry(r, value, hits, found):
    v = {k: x for k, x in (value or {}).items() if k not in KEPT}
    return {"id": r["id"], "action": r["action"], "found": found, "ids": hits, "value": v,
            "was": (value or {}).get("was"), "by": r["username"] or (value or {}).get("by"), "at": r["at"]}


def apply(db, pid, data, rows=None):
    """Apply the profile's edits to its assembled records (the page's shape, see records.py) and list them under
    data["edits"]: [{id, action, found, ids (events it changed), value, was, by, at}]. Returns data, unchanged (no
    "edits" either) when the profile has none, so records nobody corrected are served exactly as imported. rows: the
    edits to apply, as _rows gives them: those there'd be, with an export's not saved yet (corrected_here.py), or those someone
    has already (phone_review.py); a merge then says which event went into the first too ("other_id"), as it does on a phone."""
    given = rows is not None
    rows = rows if given else _rows(db, pid)
    listed = []
    data.pop("edits", None)   # never one an import brought along (an export's data.json)
    data.pop(HIDDEN, None)   # (#1905) nor its hidden keys: only this apply sets them
    data.pop(FILES, None)
    if not rows:
        return data
    events, details, costs = list(data.get("events") or []), data.get("details") or {}, data.get("costs") or []
    labs = data.get("labs") or []
    files = [(e, d["url"]) for e in sorted(events, key=lambda e: e["id"])   # (before a merge gives one the other's file)
             if isinstance(d := details.get(str(e["id"])), dict) and d.get("type") == "file" and isinstance(d.get("url"), str)]
    hidden, folded, moved = set(), {}, False   # folded: id of a merged-in event -> the id it went into
    hid_by = {}   # id of an event hidden by its own edit -> (that edit's id, its "only")
    days = set()   # the lab days whose lists change: one merged into, or listing an event hidden or merged in (#889)

    rd_rows = [(r, v if isinstance(v := _dec(r["value"]), dict) else {}) for r in rows if r["action"] == "result_day"]
    event_rows = [r for r in rows if r["action"] != "result_day"]
    from . import drawdates
    imported = None   # what drawdates.Draws goes by from before a row moved anything
    if rd_rows:
        imported = drawdates.imported(events, details, {r["id"]: v["first"] for r, v in rd_rows if isinstance(v.get("first"), int)})
        rd_listed, rd_moved = _apply_result_days(rd_rows, events, details, labs, days, imported[2])
        listed.extend(rd_listed)
        moved = moved or rd_moved

    index = {}
    for e in events:
        for k in keys_of(e):
            index.setdefault(k, []).append(e)

    def entry(r, value, hits, found):
        v = {k: x for k, x in (value or {}).items() if k not in KEPT}
        return {"id": r["id"], "action": r["action"], "found": found, "ids": [e["id"] for e in hits], "value": v,
                "was": (value or {}).get("was") or (_was(hits[0]) if hits else None),
                "by": r["username"] or (value or {}).get("by"), "at": r["at"]}   # by: an export's, by name (#589)

    def found(key, held, gone=None):   # the events an edit finds: by its key and, of those sharing it, the one holding what it held (#937)
        gone = hidden | set(folded) if gone is None else gone
        return [e for e in index.get(key, []) if e["id"] not in gone and (held is None or held & (
            held_as[e["id"]] if e["id"] in held_as else holds(e.get("k"), details.get(str(e["id"])), lambda i: details.get(str(i)))))]

    def to_kind(e, k):
        e["k"] = k
        d = details.get(str(e["id"]))
        if k != encounters.CONTACT and isinstance(d, dict) and d.get("note") == encounters.VISIT_NOTE:
            details[str(e["id"])] = {x: v for x, v in d.items() if x != "note"}

    kind_set, rules = set(), []   # kind_set: events moved on their own, which a rule leaves alone

    # (drawdates.py) the dates of lab days and lab events: applied first, whatever is hidden or merged
    dates, draws, held_as = [], None, {}   # held_as: what each lab day and lab event held before
    for r in [r for r in event_rows if r["action"] == "date"]:
        value = _dec(r["value"])
        value = value if isinstance(value, dict) else {}
        hits = [e for e in found(crypto.dec(r["target_key"]), _held(value)) if e.get("k") in LAB_KINDS]
        if hits:
            dates.append((r, value, hits))
    if dates:
        from . import crossmatch, summary
        zone_of = functools.lru_cache(None)(lambda uid: summary.time_zone(db, uid))
        dated = {r["id"] for r, _, _ in dates}
        event_rows = [r for r in event_rows if r["id"] not in dated]
        held_as = {e["id"]: holds(e["k"], details.get(str(e["id"])), lambda i: details.get(str(i))) for e in events if e.get("k") in LAB_KINDS}
        joins = {}   # the lab days and lab events merged, as folded has them once what's hidden is left out
        for r in (r for r in event_rows if r["action"] == "merge"):
            try:
                value = _dec(r["value"]) or {}
                a, b = found(crypto.dec(r["target_key"]), _held(value), joins), found(crypto.dec(r["other_key"] or ""), _held(value, "other_holds"), joins)
            except (TypeError, ValueError, KeyError, AttributeError):   # (listed as not applied below)
                continue
            if a and b and a[0] is not b[0] and a[0].get("k") in LAB_KINDS and mergeable(a[0]["k"], b[0].get("k")):
                joins[b[0]["id"]] = a[0]["id"]
        draws = drawdates.Draws([(r["id"], value.get("t"), _zone(r, value, zone_of), [e["id"] for e in hits]) for r, value, hits in dates],
                                joins, events, details, labs, imported)
        made, changed, applied = draws.place(details)
        events, days, moved = [*events, *made], days | changed, True

    def one(r, value):   # an edit applied; one that fails on what it finds is listed as not applied (#1190)
        nonlocal moved
        hits = found(crypto.dec(r["target_key"]), _held(value))
        a = r["action"]
        if a == "merge":
            others = found(crypto.dec(r["other_key"] or ""), _held(value, "other_holds"))
            if not hits or not others or hits[0] is others[0] or not mergeable(hits[0].get("k"), others[0].get("k")):
                listed.append(entry(r, value, hits[:1], False))   # (#1023) one of kinds that can't be one: not applied
                return
            first, second = hits[0], others[0]
            hides = loses_file(db, pid, details.get(str(first["id"])), details.get(str(second["id"])))
            _merge(first, second, details)
            days.add(str(first["id"]))
            folded[second["id"]] = first["id"]
            listed.append({**entry(r, value, [first], True), "ids": [first["id"]], "other": _was(second), **({"hides": True} if hides else {}),
                           **({"other_id": second["id"]} if given or config.PHONE else {})})
            return
        for e in hits:
            if a == "hide":
                hid_by[e["id"]] = (r["id"], bool(value.get("only")))
                hidden.add(e["id"])
            elif a == "rename" and value.get("title"):
                e["title"] = value["title"]
            elif a == "date" and value.get("t"):
                _moved(e, value["t"])
                moved = True
            elif a == "kind" and e.get("k") in MOVABLE and value.get("k") in MOVABLE:
                to_kind(e, value["k"])
                kind_set.add(e["id"])
            elif a == "not_stay" and e.get("k") == "stay":
                e["k"] = "visit"
                e.pop("end", None)
                d = details.get(str(e["id"]))
                details[str(e["id"])] = {**(d if isinstance(d, dict) else {}), "type": "visit",
                                         "note": "Recorded as a hospital stay; marked in Sanguity as not one."}
                if value.get("title"):
                    e["title"] = value["title"]
        listed.append(entry(r, value, hits, bool(hits)))

    for r in sorted(event_rows, key=lambda r: (r["action"] == "merge", r["id"])):
        value = _dec(r["value"]) or {}
        if r["action"] == RULE:
            rules.append((r, value))
            continue
        try:
            one(r, value)
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
            listed.append(entry(r, value, [], False))

    sources = {str(i): source_of(x) for i, x in (data.get("imports") or {}).items() if isinstance(x, dict)}
    alike = {}   # the events a rule can move by their source and title, so many rules don't each look at every event
    for e in events if rules else ():
        if e["id"] not in hidden and e["id"] not in folded and e["id"] not in kind_set:
            alike.setdefault((sources.get(str(e.get("imp"))), str(e.get("title") or "").strip().casefold()), []).append(e)
    for r, value in rules:   # after the entries' own edits, so they match what the page shows
        title = str(value.get("title") or "").strip().casefold()
        source = value.get("source")
        hits = [e for e in (alike.get((source, title), ()) if source is None or isinstance(source, str) else ())
                if e.get("k") == value.get("from") and value.get("k") in MOVABLE]
        for e in hits:
            to_kind(e, value["k"])
        listed.append({**entry(r, value, hits, bool(hits)), "was": {"k": value.get("from"), "title": value.get("title")}})

    # (#950) a lab day hidden hides the lab events it lists, and one all of whose lab events are hidden goes with them;
    # the lab events hidden are kept apart for crossmatch.unlisted, their results in Labs on no lab day
    kinds = {e["id"]: e.get("k") for e in events}
    for e in events:
        ids = (details.get(str(e["id"])) or {}).get("ids") if e.get("k") == "lab" else None
        if isinstance(ids, list) and e["id"] in hidden:
            with_it = [i for i in ids if kinds.get(i) == "labitem"] + (draws.hidden_with(e["id"], *hid_by[e["id"]]) if draws else [])
            hidden.update(with_it)
            for i in with_it:
                hid_by.setdefault(i, hid_by[e["id"]])
    for e in events:
        ids = (details.get(str(e["id"])) or {}).get("ids") if e.get("k") == "lab" else None
        if isinstance(ids, list) and ids and all(i in hidden for i in ids):
            hidden.add(e["id"])
    if hidden:   # (#1905) before a merge's folded ones (gone into another) or a lab day's details go
        data[HIDDEN] = {k for e in events if e["id"] in hidden for k in marked_keys(e)}
    off = [e for e in events if e["id"] in hidden and e.get("k") == "labitem"]
    if off:
        data[UNLISTED] = {"events": off, "details": {str(e["id"]): details[str(e["id"])] for e in off if str(e["id"]) in details}}
    gone = hidden | set(folded)
    if any(e["id"] in gone for e, _ in files):
        data[FILES] = files
    if gone:
        for i in gone:
            details.pop(str(i), None)
        into = {}
        for i in folded:
            j = folded[i]
            while j in folded:
                j = folded[j]
            into[i] = j
        lists = [(k, d) for k, d in details.items() if isinstance(d, dict) and isinstance(d.get("ids"), list)]
        # (#972) a lab event merged into another is listed where that one is: each listed by one lab day, its own (or
        # the first to list one merged into it), and a lab day left listing nothing goes (as one whose are hidden, #950)
        lister = {}
        for k, d in lists:
            for i in d["ids"]:
                if i not in gone:
                    lister.setdefault(i, k)
        emptied, targets = set(), set(into.values())
        for k, d in lists:
            if any(i in gone or i in targets for i in d["ids"]):   # (one merged into: said for what it holds now)
                ids = []
                for i in d["ids"]:
                    i = into.get(i, i)
                    if i not in hidden and i not in ids and lister.setdefault(i, k) == k:
                        ids.append(i)
                if d["ids"] and not ids and d.get("type") == "labday":
                    emptied.add(int(k) if str(k).isdigit() else k)
                d["ids"] = ids
                days.add(k)
        for i in emptied:
            details.pop(str(i), None)
        gone |= emptied
        events = [e for e in events if e["id"] not in gone]
        costs = _fold_costs([c for c in costs if not (isinstance(c, dict) and c.get("id") in hidden)], folded)
    if draws:
        into = {}
        for i in folded:
            into[i] = folded[i]
            while into[i] in folded:
                into[i] = folded[into[i]]
        draws.mark(details, into, {i: h for i, (h, _) in hid_by.items()}, crossmatch.not_same(db, pid), crossmatch.linked(db, pid))
        here = {e["id"] for e in events}
        up = {i: k for k, d in details.items() if isinstance(d, dict) and d.get("type") == "labday" for i in d.get("ids") or []}
        for r, value, hits in dates:
            ids = applied.get(r["id"])
            ids = list(dict.fromkeys(x for i in ids or () for x in (*([int(up[i])] if i in up else []), i) if x in here)) or [e["id"] for e in hits]
            listed.append(_rd_entry(r, value, ids, r["id"] in applied))
    common.lab_days_counted(events, details, days)   # (#889) a lab day said for what it lists now
    if moved:
        events.sort(key=lambda e: str(e.get("t") or ""))
    data.update(events=events, details=details, labs=labs, costs=costs, edits=sorted(listed, key=lambda x: x["id"]))
    return data


def _fold_costs(costs, folded):
    """The Costs rows once merged events are folded in (#924): one row an event. A merged-in event's row moves to the
    event it went into (followed through a merge of that one) when that has none; when it has one, that's kept, the
    merged-in row filling in only the fields it lacks, as its detail does, so the claim's share is counted once."""
    def into(i):
        while i in folded:
            i = folded[i]
        return i
    out, own, drop = list(costs), {}, set()   # own: the place of each event's own row
    for n, c in enumerate(costs):
        if isinstance(c, dict) and c.get("id") not in folded:
            own.setdefault(c.get("id"), n)
    for n, c in enumerate(costs):
        if not (isinstance(c, dict) and c.get("id") in folded):
            continue
        to = into(c["id"])
        if to in own:
            have = out[own[to]]
            out[own[to]] = {**have, **{k: v for k, v in c.items() if k != "id" and have.get(k) in (None, "", [])}}
            drop.add(n)
        else:
            out[n], own[to] = {**c, "id": to}, n
    return [c for n, c in enumerate(out) if n not in drop]


ROWS_FROM = "rowsFrom"   # (#972) a result's details: [import, time] of the lab event each row came in, where not its own
FOLDED = "folded"        # (#972) an event: [[import, time]] of the lab events merged into it, whose rows it holds (and
#                          the series their results are in, records._row_series)


def _plain(x):
    return x is None or isinstance(x, (str, int, float))


def folded(e):
    """An event's FOLDED, () for none; on a phone [[import, time, more...]], whatever a file has there."""
    x = e.get(FOLDED)
    if not config.PHONE:
        return x or ()
    return [f for f in x if isinstance(f, list) and len(f) > 1 and _plain(f[0]) and _plain(f[1])] if isinstance(x, list) else ()


def listed(d):
    """The ids of the lab events a lab day's details list; on a phone each once, whatever a file has there."""
    if not config.PHONE:
        return (d or {}).get("ids") or []
    ids = d.get("ids") if isinstance(d, dict) else None
    return list(dict.fromkeys(i for i in ids if isinstance(i, str) or type(i) is int and abs(i) < 2 ** 63)) if isinstance(ids, list) else []


def rows_from(e, d):
    """(#972) Where each of a result's rows came in, (import, time): the lab event's own, else the one merged into it
    whose row it is (its details' ROWS_FROM). The drawer finds a row's result in that import on that day (drawer.js
    rowPoint, crossmatch._rows)."""
    rows = d.get("rows") if isinstance(d, dict) and isinstance(d.get("rows"), list) else []
    at = d.get(ROWS_FROM) if isinstance(d, dict) and isinstance(d.get(ROWS_FROM), list) else []
    return [tuple(at[r]) if r < len(at) and isinstance(at[r], list) and len(at[r]) == 2
            and all(x is None or isinstance(x, (int, str)) for x in at[r]) else (e.get("imp"), e.get("t"))
            for r in range(len(rows))]


def _padded(x, n):
    x = list(x)[:n] if isinstance(x, list) else []
    return x + [None] * (n - len(x))


def _merge(first, second, details):
    counted = [x.get("abn") for x in (first, second)]
    if second.get("abn") and not first.get("abn"):
        first["abn"] = second["abn"]
    if first.get("k") == second.get("k") and first["k"] not in LAB_KINDS and second.get("sub") and not first.get("sub"):
        # its line under the title: a visit's clinician and clinic, which a share link says; sub_t: whose day it's from (the link's dates)
        first["sub"], first["sub_t"] = second["sub"], second.get("sub_t") or second.get("t")
    a, b = details.get(str(first["id"])), details.get(str(second["id"]))
    d = dict(a) if isinstance(a, dict) else {}
    if isinstance(b, dict):
        theirs = b.get("rows") if isinstance(b.get("rows"), list) else []
        for k, v in b.items():
            if (k not in d or d[k] in (None, "", [])) and not (theirs and k in ("rows", "keys", ROWS_FROM)):
                d[k] = v
        if isinstance(d.get("ids"), list) and isinstance(b.get("ids"), list):   # (#915) a lab day merged in: its list too
            d["ids"] = d["ids"] + [i for i in b["ids"] if i not in d["ids"]]
        if theirs:   # (#972) a lab event merged in: its rows too, each saying where it came in, so its result finds it
            mine = d.get("rows") if isinstance(d.get("rows"), list) else []
            if isinstance(d.get("keys"), list) or isinstance(b.get("keys"), list):
                d["keys"] = _padded(d.get("keys"), len(mine)) + _padded(b.get("keys"), len(theirs))
            d[ROWS_FROM] = _padded(d.get(ROWS_FROM), len(mine)) + [list(x) for x in rows_from(second, b)]
            d["rows"] = mine + theirs
            # and the event the times and imports of the lab events it holds rows of, for its lab day's badge
            # (crossmatch._draws, util-app.js labDraws): their results are its lab day's
            first[FOLDED] = [*folded(first), [second.get("imp"), second.get("t")], *folded(second)]
            if all(isinstance(n, int) and not isinstance(n, bool) for n in counted):   # its flagged rows, both's
                first["abn"] = counted[0] + counted[1]
    d["merged"] = (d.get("merged") or []) + [{**_was(second), "imp": second.get("imp")}]   # imp: its source (#100)
    details[str(first["id"])] = d


# ---------------------------------------------------------------- adding and removing

class EditError(ValueError):
    """An edit that can't be made, said in plain language."""


def _event(db, pid, eid):
    r = db.execute("SELECT body FROM events WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
    if not r:
        raise EditError("There's no such event in this profile's records.")
    return field_kinds.unnoted("event", _dec(r["body"]))


def _insert(db, pid, uid, action, key, value, other=None, at=None):
    return db.execute("""INSERT INTO edits(profile_id, target, target_key, action, other, other_key, value, created_by, at)
                         VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (pid, target_hash(key), crypto.enc(key), action,
                       None if other is None else target_hash(other), None if other is None else crypto.enc(other),
                       _enc(value), uid, at or dbm.now())).lastrowid


def _bump(db, pid):
    from . import records
    records._bump(db, pid)


def follow_rebuild(db, pid, before, after):
    """After a rebuild of the setup build: an edit whose event came back with a new title follows it. `before` and
    `after` are the build's events (bodies, as imported) before and after. An edit's content key that no event in
    `after` answers to moves to the event of the same kind at the same minute (for a "build:d:" key, the same day),
    but only when that time holds exactly one such event before and one after, so it can't land on the wrong one.
    Keyed events are left alone: their key doesn't change with their title. Call inside the import's transaction.
    Returns how many edits moved."""
    moves = {}
    for make, width in ((content_key, 16), (day_key, 10)):
        slots = ({}, {})
        for side, events in zip(slots, (before, after)):
            for e in events:
                if isinstance(e, dict) and not (isinstance(e.get("key"), str) and e["key"].strip()):
                    side.setdefault((e.get("k"), str(e.get("t") or "")[:width]), []).append(e)
        now = {make(e.get("k"), e.get("t"), e.get("title")) for es in slots[1].values() for e in es}
        for slot, old in slots[0].items():
            new = slots[1].get(slot) or []
            if len(old) == 1 and len(new) == 1:
                was, to = make(old[0].get("k"), old[0].get("t"), old[0].get("title")), make(new[0].get("k"), new[0].get("t"), new[0].get("title"))
                if was != to and was not in now:
                    moves[was] = to
    if not moves:
        return 0
    moved = 0
    for r in db.execute("SELECT id, target_key, other_key FROM edits WHERE profile_id=?", (pid,)).fetchall():
        tk, ok = crypto.dec(r["target_key"]), crypto.dec(r["other_key"]) if r["other_key"] else None
        if tk in moves or ok in moves:
            tk, ok = moves.get(tk, tk), moves.get(ok, ok) if ok else None
            db.execute("UPDATE edits SET target=?, target_key=?, other=?, other_key=? WHERE id=?",
                       (target_hash(tk), crypto.enc(tk), None if ok is None else target_hash(ok),
                        None if ok is None else crypto.enc(ok), r["id"]))
            moved += 1
    from . import doccat
    doccat.move_keys(db, pid, moves)   # (#1879) the documents' catalogue rows, found by the same keys, move with them
    from . import lookmarks
    lookmarks.move_keys(db, pid, moves)   # (#1671) and Waiting for you's answers about the records
    from . import appeals
    appeals.move_keys(db, pid, moves)   # (#1673) and the appeals of claims, each found by its claim's key
    return moved


def _detail(db, pid, eid):
    """The details of the profile's event eid as stored, or None."""
    r = db.execute("SELECT detail FROM events WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
    return _dec(r["detail"]) if r else None


def _holds_now(db, pid, event_id, e):
    """holds() of an event as stored, sorted, for an edit to keep (#937)."""
    if e.get("k") not in LAB_KINDS:
        return []
    return sorted(holds(e.get("k"), _detail(db, pid, event_id), lambda i: _detail(db, pid, i)))


def add(db, pid, uid, action, event_id, title=None, t=None, other_id=None, k=None, batch=None):
    """Record an edit of the event with this id (as the page has it now). A second edit of the same kind to the same
    event replaces the first. `batch`: the id shared by the edits made at once to similar entries. Call inside a
    transaction. Returns (edit id, the event as imported)."""
    if action not in ACTIONS:
        raise EditError("Unknown kind of edit.")
    e = _event(db, pid, event_id)
    key, value, other = key_of(e), {"was": _was(e)}, None
    held = _holds_now(db, pid, event_id, e)
    if held:
        value["holds"] = held
    if batch:
        value["batch"] = batch
    if action == "kind":
        if k not in MOVABLE:
            raise EditError("Choose one of the categories an entry can move to.")
        if e.get("k") not in MOVABLE:
            raise EditError("This kind of entry can't move to another category.")
        value["k"] = k
    elif action == "rename":
        title = (title or "").strip()
        if config.PHONE and not 1 <= len(title) <= TITLE_MAX:
            raise EditError(f"That title is too long. {TITLE_MAX} characters at most." if title else "Type a title.")
        if not title or len(title) > TITLE_MAX:
            raise EditError(f"Give a title of 1 to {TITLE_MAX} characters.")
        value["title"] = title
    elif action == "date":
        t = (t or "").strip()
        if not _TIME.match(t) or not _parse(t):
            raise EditError("Give the date as YYYY-MM-DD, with a time (THH:MM) if you know it.")
        value["t"] = (t + "T00:00:00" if len(t) == 10 else t + ":00" if len(t) == 16 else t)
        try:   # (#1190) as apply() will move it: an edit it can't apply is never saved
            _moved(dict(e), value["t"])
        except (TypeError, ValueError, OverflowError):
            raise EditError("This entry's date can't be changed to that.") from None
        from . import settings   # (here: it imports documents, which imports this module)
        if e.get("k") in LAB_KINDS and (zone := settings.effective(db, None, uid)["dates.timeZone"][0]):
            value["tz"] = zone   # what the time typed is in, beside results whose times have a UTC offset (drawdates.py)
    elif action == "hide" and e.get("k") == "lab":
        value["only"] = True   # the lab events on it then: one hidden before this was kept hides those that had left it too
    elif action == "not_stay" and e.get("k") != "stay":
        raise EditError("Only a hospital stay can be marked as not one.")
    elif action == "merge":
        if other_id is None or int(other_id) == int(event_id):
            raise EditError("Choose another event to merge with this one.")
        o = _event(db, pid, other_id)
        if not mergeable(e.get("k"), o.get("k")):   # (#1023)
            raise EditError("A lab draw can be merged only with another lab draw, and a lab result only with another lab result.")
        from . import records
        now = (records.assemble(db, pid) or {}).get("details") or {}   # (as shown: with the file of one merged in before)
        a, b = (now.get(str(i)) or _detail(db, pid, i) for i in (event_id, other_id))
        if loses_file(db, pid, a, b, work_out=True):
            raise EditError(("Each of these records holds a document, and a record can hold only one"
                             if isinstance(a, dict) and a.get("type") == "file" else
                             "The other record holds a document, and this one can't show it")
                            + ", so they weren't merged. To keep them together, open the document and use Link a record.")
        other, value["other"] = key_of(o), _was(o)
        if other == key:
            raise EditError("These two events can't be told apart, so they can't be merged.")
        other_held = _holds_now(db, pid, other_id, o)
        if other_held:
            value["other_holds"] = other_held
    same = "SELECT id, value FROM edits WHERE profile_id=? AND target=? AND action=?" + (" AND other=?" if other else "")
    args = (pid, target_hash(key), action) + ((target_hash(other),) if other else ())
    mine = _held(value)   # (#937) another import's lab event of that day keeps its own edit

    def replaced(v):
        theirs = _held(_dec(v))
        return not mine or not theirs or bool(mine & theirs)
    gone = [r for r in db.execute(same, args).fetchall() if replaced(r[1])]
    for r in gone:   # (#954) a rename of a rename: what the first moved goes back when this one is undone
        if (_dec(r[1]) or {}).get("moved"):
            from . import medications
            value["moved"] = medications.merged(value.get("moved"), _dec(r[1])["moved"])
    db.executemany("DELETE FROM edits WHERE id=?", [(r[0],) for r in gone])
    eid = _insert(db, pid, uid, action, key, value, other)
    _bump(db, pid)
    return eid, e


def _day_value(day, by, was, batch=None):
    days, mins = by or day_shift(was["t"], day)
    return {"day": day, "days": days, **({"mins": mins} if mins else {}), "was": was, **({"batch": batch} if batch else {})}


def add_result_day(db, pid, uid, key, day, was, by=None):
    """Record a result_day edit for the lab result identified by its original point_key `key`: day, the day it's to show
    on; by, how far that is from its time as imported (day_shift; None: from the day that's written with).
    Replaces any existing result_day edit for the same key. Call inside a transaction. Returns the edit's id, or None
    for a result moved back to its own day: no edit is left."""
    eid = _put_result_day(db, pid, uid, key, _day_value(valid_day(day), by, was))
    _bump(db, pid)
    return eid


def _put_result_day(db, pid, uid, key, value):
    """The edit written in place of any other of the result's, and its id; None where it's as it was imported (no edit),
    unless a lab draw's date was fixed too: that would move it. "first": the id of the first of those written in place of
    each other, which took the result out of its report (drawdates.py)."""
    old = db.execute("SELECT id, value FROM edits WHERE profile_id=? AND target=? AND action='result_day' ORDER BY id", (pid, target_hash(key))).fetchone()
    db.execute("DELETE FROM edits WHERE profile_id=? AND target=? AND action='result_day'", (pid, target_hash(key)))
    if not (value["days"] or value.get("mins")) and not any(
            ((_dec(r[0]) or {}).get("was") or {}).get("k") in LAB_KINDS
            for r in db.execute("SELECT value FROM edits WHERE profile_id=? AND action='date'", (pid,)).fetchall()):
        return None
    return _insert(db, pid, uid, "result_day", key, {**value, **({"first": (_dec(old["value"]) or {}).get("first") or old["id"]} if old else {})})


def follow_result(db, rid, now):
    """Before result rid is given what its source says of it now (now: its point), or gets back what it was: the person's
    fix of its date, found by its value as reported, goes with it. Not where its time is another too: its source moved it."""
    from . import crossmatch, records
    r = db.execute("SELECT r.profile_id, r.body, s.body AS series FROM results r JOIN series s ON s.id = r.series_id WHERE r.id=?", (rid,)).fetchone()
    was, s = (records._dec(r["body"]), records._series_body(records._dec(r["series"])) or {}) if r else (None, None)
    if not (isinstance(was, list) and was and isinstance(now, list) and now) or str(was[0]) != str(now[0]):
        return
    old, new = crossmatch.point_key(s, was), crossmatch.point_key(s, now)
    if old == new:
        return
    held = lambda key: db.execute("SELECT id, value FROM edits WHERE profile_id=? AND target=? AND action='result_day'",   # noqa: E731
                                  (r["profile_id"], target_hash(key))).fetchone()
    if (e := held(old)) and not held(new):
        value = _dec(e["value"]) or {}
        value["was"] = {**(value.get("was") or {}), "value": crossmatch._shown(now)}
        db.execute("UPDATE edits SET target=?, target_key=?, value=? WHERE id=?", (target_hash(new), crypto.enc(new), _enc(value), e["id"]))


def add_result_day_batch(db, pid, uid, items, day):
    """Record result_day edits for several results [(point_key, was) or (point_key, was, by), ...] at once under one
    batch id, each as add_result_day. Call inside a transaction. Returns the ids of the edits there are."""
    day = valid_day(day)
    if not items:
        raise EditError("No results to move.")
    batch = secrets.token_hex(8) if len(items) > 1 else None
    ids = [_put_result_day(db, pid, uid, key, _day_value(day, by[0] if by else None, was, batch)) for key, was, *by in items]
    _bump(db, pid)
    return [i for i in ids if i is not None]


def add_batch(db, pid, uid, action, event_id, also=(), title=None, k=None, rule=False):
    """A rename or a change of category made to the open event and, at once, to the similar entries chosen (`also`,
    ids from similar()), and, for a change of category with `rule`, kept for new imports from that source. One undo
    takes them all back. Call inside a transaction. Returns (edit ids, the open event as imported, the rule's id)."""
    if action not in ("rename", "kind"):
        raise EditError("Only a rename or a change of category can be made to similar entries.")
    if rule and action != "kind":
        raise EditError("Only a change of category can be kept for new imports.")
    also = [i for i in dict.fromkeys(int(i) for i in also or ()) if i != int(event_id)]
    if len(also) > SIMILAR_MAX:
        raise EditError(f"At most {SIMILAR_MAX} similar entries can be changed at once.")
    look = similar(db, pid, event_id)
    allowed = {x["id"] for x in look["items"]}
    if any(i not in allowed for i in also):
        raise EditError("Some of those entries aren't like this one any more; open it again to see them.")
    batch = secrets.token_hex(8) if (also or rule) else None
    first, e = add(db, pid, uid, action, event_id, title=title, k=k, batch=batch)
    ids = [first] + [add(db, pid, uid, action, i, title=title, k=k, batch=batch)[0] for i in also]
    rule_id = None
    if rule:
        shown = look["event"]
        rk = "rule:" + _h(look["source"], shown["k"], shown["title"])
        db.executemany("DELETE FROM edits WHERE id=?", [(r[0],) for r in db.execute(
            "SELECT id FROM edits WHERE profile_id=? AND target=? AND action=?", (pid, target_hash(rk), RULE)).fetchall()])
        rule_id = _insert(db, pid, uid, RULE, rk, {"k": k, "from": shown["k"], "title": shown["title"],
                                                   "source": look["source"], "label": look["label"], "batch": batch})
    return ids, e, rule_id


def similar(db, pid, event_id):
    """The entries that look like this one, as the page shows it: the same source, kind and title (letter case and
    spaces aside), not hidden. {"event": {k, title}, "source", "label", "items": [{id, t, title}]}."""
    from . import records
    data = records.assemble(db, pid) or {}
    events = data.get("events") or []
    e = next((x for x in events if x.get("id") == int(event_id)), None)
    if e is None or e.get("synthetic"):
        raise EditError("There's no such event in this profile's records.")
    imps = data.get("imports") or {}
    imp = imps.get(str(e.get("imp"))) or {}
    src, title = source_of(imp), str(e.get("title") or "").strip().casefold()
    items = [{"id": x["id"], "t": x.get("t"), "title": x.get("title")} for x in events
             if x is not e and not x.get("synthetic") and x.get("k") == e.get("k")
             and str(x.get("title") or "").strip().casefold() == title
             and source_of(imps.get(str(x.get("imp"))) or {}) == src]
    return {"event": {"k": e.get("k"), "title": e.get("title")}, "source": src,
            "label": imp.get("name") or imp.get("label") or "", "items": items}


def moved(db, pid, edit_id, rec):
    """(#954) Keep with a rename what it moved of its medications' (medications.follow), for its undoing."""
    r = db.execute("SELECT value FROM edits WHERE id=? AND profile_id=?", (edit_id, pid)).fetchone()
    if r and rec:
        from . import medications
        value = _dec(r["value"]) or {}
        db.execute("UPDATE edits SET value=? WHERE id=?", (_enc({**value, "moved": medications.merged(value.get("moved"), rec)}), edit_id))


def remove(db, pid, edit_id):
    """Remove an edit (undo it), with the rest of its batch (the similar entries changed with it, and a rule made
    then). Returns what it was, {"action", "was", "n", "moved", "actions"} (n: edits removed; moved: what renames among them moved
    of their medications', #954, for medications.back; actions: of each of them), or None if there's no such edit."""
    r = db.execute("SELECT action, value FROM edits WHERE id=? AND profile_id=?", (edit_id, pid)).fetchone()
    if not r:
        return None
    value = _dec(r["value"]) or {}
    gone, recs, actions = [edit_id], [value.get("moved")], {r["action"]}
    if value.get("batch"):
        for x in db.execute("SELECT id, action, value FROM edits WHERE profile_id=? AND id<>?", (pid, edit_id)).fetchall():
            v = _dec(x["value"]) or {}
            if v.get("batch") == value["batch"]:
                gone.append(x["id"])
                recs.append(v.get("moved"))
                actions.add(x["action"])
    db.executemany("DELETE FROM edits WHERE id=?", [(i,) for i in gone])
    _bump(db, pid)
    was = value.get("was") if isinstance(value.get("was"), dict) or not config.PHONE else None
    was = was or ({"k": value.get("from"), "title": value.get("title")} if r["action"] == RULE else None)
    out = {}
    for rec in recs:
        if rec:
            from . import medications
            out = medications.merged(out, rec)
    return {"action": r["action"], "was": was, "n": len(gone), "moved": out, "actions": actions}


def listing(db, pid):
    """The profile's edits as apply() lists them, with whether each found its event in the current records."""
    from . import records
    return (records.assemble(db, pid) or apply(db, pid, {"events": [], "details": {}, "costs": []})).get("edits", [])


# ---------------------------------------------------------------- corrections.json

def corrections_file():
    """Where an install keeps corrections.json, as build.py reads it: SANGUITY_CORRECTIONS, else the copy the
    Docker setup puts beside the build (docker/setup.py), else next to build.py."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for p in (os.environ.get("SANGUITY_CORRECTIONS"), os.path.join(config.BUILD_DIR, "corrections.json"),
              os.path.join(root, "corrections.json")):
        if p and os.path.isfile(p):
            return p
    return None


def migrate_corrections(db):
    """Once: turn the event corrections in an existing corrections.json into edits on the first profile, so build.py
    no longer applies them (its milestones server/milestones.py moves into settings). Each
    not_hospital_stays entry {date, org, title} becomes a not_stay edit of the stay that day at that organisation;
    with a title (build.py also renamed that day's "Hospital admission" visit to it), that visit is renamed and the
    stay merged into it, so one visit remains, as before. Returns how many edits it made (None: nothing to do)."""
    from . import repairs
    if dbm.meta_get(db, MIGRATED):
        repairs.tried(db, "edits.corrections")
        return None
    path = corrections_file()
    pid = db.execute("SELECT id FROM profiles ORDER BY id LIMIT 1").fetchone()
    if not path or not pid:
        repairs.tried(db, "edits.corrections", owed=bool(path))   # nothing to move; or a file waiting for a profile
        return None   # tried again on the next start
    try:
        corr = json.loads(crypto.read_file(path).decode("utf-8"))
        if not isinstance(corr, dict) or not isinstance(corr.get("not_hospital_stays") or [], list):
            raise ValueError("not corrections")
    except (OSError, ValueError, crypto.KeyError_) as e:   # left as it is; the app still starts
        print(f"corrections.json can't be read ({type(e).__name__}); its event corrections weren't moved into the app. "
              "It's tried again at the next start.", flush=True)
        repairs.tried(db, "edits.corrections", ["corrections.json"])
        return None
    from .importers.common import _stay_title
    n = 0
    with dbm.transaction(db):
        for x in corr.get("not_hospital_stays") or []:
            if not isinstance(x, dict) or not str(x.get("date") or "")[:10]:
                continue
            day, org, title = str(x["date"])[:10], x.get("org") or "", (x.get("title") or "").strip()
            why = {"why": x["why"]} if x.get("why") else {}
            stay = day_key("stay", day, _stay_title(org))
            _insert(db, pid[0], None, "not_stay", stay, {"was": {"k": "stay", "t": day, "title": _stay_title(org)}, **why})
            n += 1
            if title:
                visit = day_key("visit", day, "Hospital admission")
                was = {"k": "visit", "t": day, "title": "Hospital admission"}
                _insert(db, pid[0], None, "rename", visit, {"was": was, "title": title[:TITLE_MAX], **why})
                _insert(db, pid[0], None, "merge", visit, {"was": was, "other": {"k": "visit", "t": day, "title": _stay_title(org)}, **why}, other=stay)
                n += 2
        dbm.meta_set(db, MIGRATED, str(dbm.now()))
        if n:
            _bump(db, pid[0])
    repairs.tried(db, "edits.corrections")
    return n


def repair_state(db):
    """migrate_corrections' (repairs.py)."""
    from . import repairs
    return repairs.state(db, {"edits.corrections": lambda: not dbm.meta_get(db, MIGRATED)})


def leftover_corrections():
    """Event corrections still in corrections.json after the migration: they are no longer read."""
    path = corrections_file()
    try:
        corr = json.loads(crypto.read_file(path).decode("utf-8")) if path else {}
        return len(corr.get("not_hospital_stays") or [])
    except (OSError, ValueError, TypeError, AttributeError, crypto.KeyError_):
        return 0
