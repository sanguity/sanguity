"""Visit prep (#1668, design 2026-12-11-visit-prep): questions, notes and references for an
upcoming appointment. The appointment's identity (ident); the tables (schema step PREP-1) read as one person sees them
(preps): shared items and that person's own private ones, never another's, whatever their role (_visible, which every
read of the items uses); each prep's appointment upcoming, past or missing; references read live from the records;
what may be pulled in since the last visit (candidates, visit-prep 6); after the visit: the visit it was, offered
(match_visit), done, carried and followed up (visit-prep 7).

The appointment's identity is its source key, else its date, title and place as the import gave them, untrimmed. The
calendar feed hashes it into each event's UID (calendar._uid), so it must never change by a byte. A prep keeps it,
inside its sealed body.

Nothing here reads a clock: today is the caller's (summary.today in the routes). An appointment's, a visit's and a
result's day is the reader's own (day: summary.days), as today is."""
import datetime
import json
import re

from . import clock, crypto, db as dbm, edits, records, stale, summary

KINDS = ("question", "note", "journal", "result", "followup")
REFS = ("journal", "result", "followup")   # the kinds that point at a record, read live when shown
STATES = ("open", "asked", "not_asked")
GONE = "No longer in the records"   # a reference whose record is gone, kept so the person can remove it
MOVED = "Its date was changed; add it again"   # a result's, there still on another day than it was added with (its "was", _ref)
GONE_JOURNAL = "No longer in the journal"
_ITEM_COLS = "id, prep_id, private_to, position, body, created_by, created_name, created, changed_by, changed_name, changed"
_PREP_COLS = "id, body, created_by, created_name, created, changed_by, changed_name, changed"

TEXT_MAX, ANSWER_MAX, ITEMS_MAX, PREPS_MAX = 1000, 2000, 60, 200
# (visit-prep 8, re-review N1) the items a profile keeps at most as an export loads (restore), as each account sees them
# (the shared ones, and its own: never another's Only me ones, re-review 2 A): twice
# every prep full, the general one too, (PREPS_MAX + 1) * ITEMS_MAX. Typing in stops each prep at ITEMS_MAX; only a prep
# removed (its others' private items moved to the general prep) and a draft unfolded go past it, so this leaves an export
# of any profile the app made room, and keeps one hand-made file from filling a profile with ~850,000 (a slow page after)
ALL_ITEMS_MOST = 2 * (PREPS_MAX + 1) * ITEMS_MAX
NO_PREP = "That visit prep isn't here any more."
NO_ITEM = "That item isn't in this visit prep any more."
NO_APPT = "That appointment isn't among the upcoming ones in the records."
NO_RECORD = "That record isn't in this profile's records."
SAME_APPT = "There's already a visit prep for that appointment."
OWNER_ONLY = "Only an owner can remove a visit prep that holds someone else's shared items."
WRITER_ONLY = "Only the person who wrote it can make it “Only me”."
PREPS_SAID = f"This profile has {PREPS_MAX} visit preps, the most it keeps: remove one you no longer need first."
ITEMS_SAID = f"This visit prep holds {ITEMS_MAX} items, the most it can: remove one first."
KIND_SAID = "That isn't something a visit prep can hold."
REF_SAID = "That isn't a record a visit prep can point to."
STATE_SAID = "An item can be open, asked or not asked."
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class PrepError(ValueError):
    """Something that can't be saved, in plain words (the routes' 400)."""


class NotHere(Exception):
    """What the request names isn't there, or isn't this person's to see (the routes' 404)."""


class Taken(Exception):
    """Another visit prep has that appointment (the routes' 409)."""


def ident(u):
    """An upcoming item's identity, as the calendar feed has always made it."""
    return "upcoming|" + (u.get("key") or f"{u.get('t')}|{u.get('title')}|{u.get('where')}")


def _seal(obj):
    """A prep's or an item's body, sealed (atrest.FIELDS lists both)."""
    return crypto.enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _open(text):
    return json.loads(crypto.dec(text))


def _visible(uid):
    """The one rule of which items a person sees: the shared ones and their own private ones. Never another's, an
    owner's role neither (access to the profile itself is the routes' need). Every read of visit_prep_items uses it."""
    return "(private_to IS NULL OR private_to = ?)", (uid,)


def _items(db, pid, uid, lost=None):
    """[(row, body)]: the profile's items this person may see, by position, then id. A body is an object, or a string:
    a questions draft schema step 68 (PREP-2) moved in (read as its lines, _draft_items); anything else is passed over, its
    prep's id (None: the general one) added to lost."""
    where, args = _visible(uid)
    out = []
    for r in db.execute(f"SELECT {_ITEM_COLS} FROM visit_prep_items WHERE profile_id=? AND {where} ORDER BY position, id",
                        (pid, *args)).fetchall():
        r = dict(zip(_ITEM_COLS.split(", "), r))
        b = _open(r["body"])
        if isinstance(b, (dict, str)):
            out.append((r, b))
        elif lost is not None:
            lost.add(r["prep_id"])
    return out


def count_items(db, pid, uid):
    """How many of the profile's items this person sees (the diagnostic report's count)."""
    where, args = _visible(uid)
    return db.execute(f"SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=? AND {where}", (pid, *args)).fetchone()[0]


def _item(r, b, uid):
    return {"id": r["id"], "kind": b.get("kind"), "text": b.get("text") or "", "ref": b.get("ref"),
            "state": b.get("state") or "open", "answer": b.get("answer") or "", "followup": b.get("followup"),
            "carried_from": b.get("carried_from"), "private": r["private_to"] is not None,
            "mine": r["created_by"] == uid, "position": r["position"],
            "by": r["created_name"], "at": r["created"], "changed": r["changed"], "changed_by": r["changed_name"],
            "rev": stale.rev(r)}


DRAFT_STEP = 10_000   # a moved draft's line n reads as item -(row id * DRAFT_STEP + n + 1): below 0, never a row's id


def _draft_id(rid, n):
    return -(rid * DRAFT_STEP + n + 1)


def _draft_items(r, text, uid):
    """A moved questions draft (PREP-2) as its lines, one question each, private to its writer, ids below 0 (unfold
    writes them as items at its writer's first change to the general prep)."""
    return [{"id": _draft_id(r["id"], n), "kind": "question", "text": q, "ref": None, "state": "open", "answer": "",
             "followup": None, "carried_from": None, "private": True, "mine": r["created_by"] == uid, "draft": True,
             "position": 0, "by": r["created_name"], "at": r["created"], "changed": r["changed"],
             "changed_by": r["changed_name"], "rev": stale.rev(r)}
            for n, q in enumerate(summary.question_list(text, most=None))]


def _records(db, pid):
    """The profile's records as the page reads them, for a result's reference: the kept ones (records.served), or, inside
    a transaction, put together afresh, never kept (as medications.of_records reads them: a change rolled back would
    leave the kept ones wrong)."""
    if db.in_transaction:
        return records.assemble(db, pid) or {}
    body = records.served(db, pid)
    return json.loads(body) if body else {}


def _live(db, pid, today, day=summary._day):
    """{ident: upcoming entry}: the records' appointments from today on, as the visit summary lists them (_upcoming).
    Read from the imports' own lists (calendar.upcoming_rows), in the order the records put them together (imports by
    id, records._merge), not from all the records: putting those together took ten years' worth half a second, on
    every read of the prep (the Overview's Up next, visit-prep 4)."""
    from . import calendar   # (here: calendar imports this module)
    now, live = today.isoformat(), {}
    for _, u in calendar.upcoming_rows(db, pid):
        if isinstance(u, dict) and (d := day(u.get("t"))) and d >= now:
            live.setdefault(ident(u), u)
    return live


def _appt(snapshot, live, today, day):
    """(the appointment as shown, its status): while it's in today's list, as the list has it now (a keyed one moved
    shows its new day); else as the prep kept it, past once its day is before today, missing otherwise."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    u = live.get(snapshot.get("ident")) if isinstance(snapshot.get("ident"), str) else None
    if u:
        return {"ident": snapshot.get("ident"), "t": u.get("t"),
                **{k: str(u.get(k) or "") for k in ("title", "who", "where")}}, "upcoming"
    shown = {k: snapshot.get(k) for k in ("ident", "t", "title", "who", "where")}
    return shown, "past" if (day(shown["t"]) or "9999") < today.isoformat() else "missing"


def _id(ref):
    """A journal entry's or follow-up's id in a reference, or None (only a whole number is one)."""
    v = ref.get("id") if isinstance(ref, dict) else None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _words_on(said, w):
    """(#1236) Of a test's results given in words (summary.words), the one a reference to the day w (as written) is: the
    newest its report flags, else the newest; None with none that day."""
    on = [p for p in said or [] if p["w"] == w]
    return next((p for p in reversed(on) if p["flag"]), on[-1] if on else None)


def _moved(data):
    """{(a result's test, its time now): the day as imported} of those whose date was fixed (edits.EDITED_DAY): a
    reference made before keeps that day, and is still the result's."""
    out = {}
    for s in data.get("labs") or []:
        marks = s.get(edits.EDITED_DAY) if isinstance(s, dict) else None
        for k, m in marks.items() if isinstance(marks, dict) else ():
            field, n = ("txt", k[1:]) if k.startswith("t") else ("pts", k)
            ps = s.get(field)
            if isinstance(m, dict) and isinstance(ps, list) and n.isdigit() and int(n) < len(ps) and isinstance(ps[int(n)], list) and ps[int(n)]:
                out[(s.get("name"), str(ps[int(n)][0]))] = m.get("was")
    return out


def _gone(ref, ps, was):
    """What an item says whose result isn't on the day it was added with: ps, its test's results now; was(p), the day one
    whose date is fixed was imported with."""
    d = ref.get("was")
    return MOVED if isinstance(d, str) and any((was(p) or p["w"]) == d for p in ps) else GONE


def _on(p):
    """{"on": the day it was for the person reading} where that isn't the day as written (its "d", which a reference
    keeps, so it's found for a reader in any time zone), else {}."""
    return {"on": p["d"]} if p["d"] != p["w"] else {}


def _ahead(p, today):
    """{"ahead": True} for a result dated after today (YYYY-MM-DD, the reader's; None: not asked), else {} (#2033)."""
    return {"ahead": True} if today and p["d"] > today else {}


def _resolve(db, pid, uid, data, items, today=None):   # data: the records, or a function giving them (read only for a result's reference)
    """Each reference item given its "target", read live from this profile's records ({...}, or None with "gone" said):
    a journal entry's kind, day, title and severity; a follow-up's text, due day and done; a result's value on that
    day (the newest that day), the report's range and its flag, as the visit summary reads them (#752),
    "ahead" where it's dated after today (#2033; a date, the reader's: None marks nothing)."""
    now = today and today.isoformat()
    from . import followups, journal, ranges, settings   # (here: followups imports calendar, which imports this module)
    refs = [i for i in items if i["kind"] in REFS]
    if not refs:
        return
    jids = sorted({x for i in refs if i["kind"] == "journal" and (x := _id(i["ref"])) is not None})
    entries = {e["id"]: e for e in journal.listing(db, pid, ids=jids)} if jids else {}
    fids = {x for i in refs if i["kind"] == "followup" and (x := _id(i["ref"])) is not None}
    fus = {f["id"]: f for f in followups.listing(db, pid, ids=fids)} if fids else {}
    series, said, moved, day = None, None, None, summary.days(db, uid)
    for i in refs:
        ref, target = i["ref"] if isinstance(i["ref"], dict) else {}, None
        if i["kind"] == "journal":
            if (e := entries.get(_id(ref))):
                target = {"kind": e["kind"], "t": e["t"], "title": e["title"], "severity": e["severity"]}
        elif i["kind"] == "followup":
            if (f := fus.get(_id(ref))):
                target = {"text": f.get("text"), "due": f.get("due"), "done": bool(f.get("done"))}
        else:
            if series is None:
                data = data() if callable(data) else data
                series, moved = list(summary.each(summary._series(data, ranges.config(settings.merged(db, pid, uid)), day))), _moved(data)
            name, unit, d = ref.get("name"), ref.get("unit"), ref.get("d")
            was = lambda p, name=name: moved.get((name, str(p["t"])))   # noqa: E731  (none that day now: the one whose date was fixed since)
            if ref.get("words") is True:   # (#1236) a result given in words
                said = summary.words(data, day) if said is None else said
                xs = (said.get(name) if isinstance(name, str) else None) or []
                x = _words_on(xs, d) or _words_on([{**p, "w": d} for p in xs if isinstance(d, str) and was(p) == d], d)
                if x is not None:
                    target = {"name": name, "unit": "", "d": d, "value": x["text"], "range": x["range"], "flag": summary.out_of_range(x), **_on({**x, "w": d}), **_ahead(x, now)}
                i["target"] = target
                if target is None:
                    i["gone"] = _gone(ref, xs, was)
                continue
            ps = [p for s in series if s["name"] == name and s["unit"] == unit for p in reversed(s["pts"])]
            pt = next((p for p in ps if p["w"] == d), None) or next((p for p in ps if d and was(p) == d), None)
            if pt is not None and isinstance(d, str):
                target = {"name": name, "unit": unit, "d": d, "value": summary.value_text(pt), "range": summary.range_text(pt),
                          "flag": summary.out_of_range(pt), **_on({**pt, "w": d}), **_ahead(pt, now)}
            if target is None:
                i["gone"] = _gone(ref, ps, was)
        i["target"] = target
        if target is None:
            i.setdefault("gone", GONE_JOURNAL if i["kind"] == "journal" else GONE)


def preps(db, pid, uid, today, data=None, results=True, lost=None, broken=None):
    """The profile's visit prep as one person (uid) sees it: {"general": {"items"}, "preps": [{id, appt, status, visit,
    done, done_at, by, at, changed, changed_by, rev, items}]}, by the appointment's shown time, then id. Every member sees
    every prep (an appointment's container); items are shared ones and this person's own private ones (_visible).
    today: a date, the caller's. Each item's `mine`: whether this person wrote it (the page offers Make it only mine on
    those, visit-prep 4). data: the records when the caller has them already put together (the visit summary's build),
    else a result's reference reads the kept ones (_records). results False (visit-prep 7 review, I2: the Overview's and a
    visit drawer's first read, which draw counts only): a result's reference left unread (no "target", no "gone"), so the
    records aren't read at all. lost, broken: sets the ids of preps are added to (None: the general one): lost, those with
    an item of this person's view that can't be read; broken, those with items that can't be listed themselves."""
    day = summary.days(db, uid)
    live = _live(db, pid, today, day) if db.execute("SELECT 1 FROM visit_preps WHERE profile_id=? LIMIT 1", (pid,)).fetchone() else {}
    out, general = [], []
    by_prep = {}
    for r, b in _items(db, pid, uid, lost):
        if isinstance(b, str):   # a moved draft: only ever in the general prep (anywhere else passed over)
            if r["prep_id"] is None:
                general.extend(_draft_items(r, b, uid))
            elif lost is not None:
                lost.add(r["prep_id"])
            continue
        (general if r["prep_id"] is None else by_prep.setdefault(r["prep_id"], [])).append(_item(r, b, uid))
    for its in (general, *by_prep.values()):   # (visit-prep 3) a place in this person's own list, as PUT and POST take it:
        for n, i in enumerate(its):          # the stored one would leave a gap where another's private item is
            i["position"] = n
    _resolve(db, pid, uid, data if data is not None else (lambda: _records(db, pid)),
             [i for i in general + [i for its in by_prep.values() for i in its] if results or i["kind"] != "result"], today)
    for r in db.execute(f"SELECT {_PREP_COLS} FROM visit_preps WHERE profile_id=?", (pid,)).fetchall():
        r = dict(zip(_PREP_COLS.split(", "), r))
        b = _open(r["body"])
        if not isinstance(b, dict):
            if broken is not None and (by_prep.get(r["id"]) or r["id"] in (lost or ())):
                broken.add(r["id"])
            continue
        appt, status = _appt(b.get("appt"), live, today, day)
        out.append({"id": r["id"], "appt": appt, "status": status, "visit": b.get("visit"), "done": bool(b.get("done")),
                    "done_at": b.get("done_at"), "by": r["created_name"], "at": r["created"], "changed": r["changed"],
                    "changed_by": r["changed_name"], "rev": stale.rev(r), "items": by_prep.get(r["id"], [])})
    out.sort(key=lambda p: (str(p["appt"]["t"]), p["id"]))
    return {"general": {"items": general}, "preps": out}


# ---------------------------------------------------------------- what the visit summary prints (visit-prep 5)

REF_WORD = {"journal": "Journal", "result": "Result", "followup": "Follow-up"}   # prep.js PREP_REF


def ref_line(i, day):
    """A reference as prep.js's prepRefLine writes it (tests/test_visitprep.py checks both alike); day(d): a day as the
    summary writes it."""
    k, t = REF_WORD.get(i.get("kind"), "Record"), i.get("target")
    if not t:
        return f"{k} · {i.get('gone') or GONE}"
    if i["kind"] == "journal":
        return " · ".join(x for x in (k, day(t.get("t")) if t.get("t") else "",
                                      (t.get("title") or "") + (f" (severity {t['severity']})" if t.get("severity") is not None else "")) if x)
    if i["kind"] == "result":
        return " · ".join(x for x in (k, day(t.get("on") or t["d"]) + (", dated ahead of today" if t.get("ahead") else "") if t.get("d") else "",
                                      " ".join(str(v) for v in (t.get("name"), t.get("value"), t.get("unit")) if v),
                                      t.get("flag"), t.get("range") and f"range {t['range']}") if x)
    return " · ".join(x for x in (k, t.get("text"), t.get("due") and f"by {day(t['due'])}", t.get("done") and "done") if x)


def print_rows(db, pid, uid, appt_ident, today, data=None, left=None):
    """(§5.6) What the visit summary prints of this person's view: the appointment's prep (by its identity; none: empty)
    or, appt_ident None, the general prep. {"questions": [{text, answer (asked, with one)}], "notes": [{text}],
    "mention": [{kind, target, gone, text}]}: shared items and their own, never another's private ones (_visible).
    No words of its own about a result: a reference's target is _resolve's, its flag the report's.
    left: a list "prep" is added to where something of what would be printed here can't be read."""
    lost, broken = set(), set()
    v = preps(db, pid, uid, today, data=data, lost=lost, broken=broken)
    chosen = next((p for p in v["preps"] if p["appt"].get("ident") == appt_ident), None) if appt_ident is not None else None
    items = v["general"]["items"] if appt_ident is None else chosen["items"] if chosen else []
    missing = None in lost if appt_ident is None else chosen["id"] in lost if chosen else bool(broken)
    if left is not None and (missing or any(i["kind"] not in ("question", "note", *REFS) for i in items)):
        left.append("prep")
    return {"questions": [{"text": i["text"], **({"answer": i["answer"]} if i["state"] == "asked" and i["answer"] else {})}
                          for i in items if i["kind"] == "question"],
            "notes": [{"text": i["text"]} for i in items if i["kind"] == "note"],
            "mention": [{"kind": i["kind"], "target": i.get("target"), "gone": i.get("gone"), "text": i["text"]}
                        for i in items if i["kind"] in REFS]}


# ---------------------------------------------------------------- what may be pulled in (visit-prep 6)

JOURNAL_MOST = 50   # (§5.3) the newest journal entries listed
RESULTS_MOST = 50   # (visit-prep 6 review) the results listed, the flagged first (a prep holds at most ITEMS_MAX)


def since(data, day, day_of=summary._day):
    """(§5.3) Where "since the last visit" starts for a prep on day (YYYY-MM-DD: its appointment's, or today's when
    that's later, as for the general prep and every one still to come): the last visit in the records before it, as
    the visit summary finds it (summary._visits: a visit, not hidden), else summary.DEFAULT_DAYS before it. day_of: a
    time's day (summary.days).
    -> {"date", "visit": True} or {"date", "visit": False, "days"}"""
    v = summary._visits(data, day, day_of)
    if v:
        return {"date": v[0]["date"], "visit": True}
    d = datetime.date.fromisoformat(day) - datetime.timedelta(days=summary.DEFAULT_DAYS)
    return {"date": d.isoformat(), "visit": False, "days": summary.DEFAULT_DAYS}


def _ref_key(kind, ref):
    ref = ref if isinstance(ref, dict) else {}
    return (kind, ref.get("name"), ref.get("unit"), ref.get("d"), ref.get("words") is True) if kind == "result" else (kind, _id(ref))


def candidates(db, pid, uid, prep_id, today):
    """(§5.3) What may be pulled into a prep (prep_id; None: the general one) since the last visit: the journal's
    entries (newest first, at most JOURNAL_MOST), the results (one per lab and unit since then: its newest flagged
    result, as the visit summary's out of range rows, else its newest; either up to today, one dated ahead only without one
    ("ahead", #2033); read as _resolve reads a reference to that day,
    its newest result that day; the flagged first, then as the summary orders them, at most RESULTS_MOST) and the open
    follow-ups (due first). Each says whether it's in the prep as this person sees it (_visible: another's private one
    never marks it). An appointment's prep starts from its day as the records' upcoming list has it now (_appt: a
    rescheduled one's new day), or today when that's sooner. Reads the kept records (_records), on demand only; writes
    nothing."""
    from . import followups, journal, ranges, settings   # (here: followups imports calendar, which imports this module)
    day, day_of = today.isoformat(), summary.days(db, uid)
    if prep_id is not None:
        b = next((b for r, b in _preps(db, pid) if r["id"] == prep_id), None)
        if b is None:
            raise NotHere(NO_PREP)
        shown, _ = _appt(b.get("appt"), _live(db, pid, today, day_of), today, day_of)   # (review: the live day, not the kept one)
        d = day_of(shown.get("t"))   # (None for a day no calendar has, "2026-11-99", #1930: today's since, never a 500)
        day = min(d or day, day)
    data = _records(db, pid)
    s = since(data, day, day_of)
    have = {_ref_key(b.get("kind"), b.get("ref")) for r, b in _items(db, pid, uid)
            if r["prep_id"] == prep_id and isinstance(b, dict) and b.get("kind") in REFS}
    ents = [e for e in journal.listing(db, pid) if (day_of(e.get("t")) or "") > s["date"]]
    ents.sort(key=lambda e: (str(e["t"]), e["id"]), reverse=True)
    cfg = settings.merged(db, pid, uid)
    series = summary._series(data, ranges.config(cfg), day_of, today.isoformat())
    key_labs = set(summary.picked(series, (cfg.get("overview") or {}).get("keyLabs") or []))   # (#1648) each unit's
    rows, moved = [], _moved(data)
    there = lambda name, unit, d, p, words: any(("result", name, unit, x, words) in have for x in (d, moved.get((name, str(p["t"])))))   # noqa: E731
    now = today.isoformat()
    recent = lambda ps: [p for p in ps if p["d"] > s["date"]]   # noqa: E731
    for x in summary.each(series):
        pts = recent(x["pts"])
        if pts:
            # (review) its newest flagged one, as the summary's out of range row, else its newest; read as a reference to
            # that day reads it (_resolve: the newest result that day)
            d = summary._latest([p for p in pts if summary.out_of_range(p)] or pts, now)["w"]
            p = next(p for p in reversed(pts) if p["w"] == d)
            rows.append({"name": x["name"], "unit": x["unit"], "d": d, **_on(p), **_ahead(p, now), "value": summary.value_text(p),
                         "range": summary.range_text(p), "flag": summary.out_of_range(p),
                         "in": there(x["name"], x["unit"], d, p, False)})
    for name, ps in summary.words(data, day_of).items():   # (#1236) those given in words, as the numbers: its newest flagged, else its newest
        ps = recent(ps)
        if ps:
            p = _words_on(ps, summary._latest([p for p in ps if p["flag"]] or ps, now)["w"])
            rows.append({"name": name, "unit": "", "d": p["w"], **_on(p), **_ahead(p, now), "value": p["text"], "range": p["range"], "flag": summary.out_of_range(p),
                         "words": True, "in": there(name, "", p["w"], p, True)})
    rows.sort(key=lambda r: r["name"].casefold())
    rows.sort(key=lambda r: (lambda d: (d <= now, d))(r.get("on") or r["d"]), reverse=True)
    rows.sort(key=lambda r: r["name"] not in key_labs)
    rows.sort(key=lambda r: not r["flag"])   # out of range first (stable: the summary's order within)
    fus = [f for f in followups.listing(db, pid) if not f.get("done")]
    fus.sort(key=lambda f: (not f.get("due"), str(f.get("due") or ""), f["id"]))
    return {"since": s,
            "journal": [{"id": e["id"], "kind": e["kind"], "t": e["t"], "title": e["title"], "severity": e["severity"],
                         "in": ("journal", e["id"]) in have} for e in ents[:JOURNAL_MOST]],
            "journal_more": max(0, len(ents) - JOURNAL_MOST), "results": rows[:RESULTS_MOST],
            "results_more": max(0, len(rows) - RESULTS_MOST),
            "followups": [{"id": f["id"], "text": f.get("text") or "", "due": f.get("due"), "in": ("followup", f["id"]) in have}
                          for f in fus]}


# ---------------------------------------------------------------- after the visit (visit-prep 7)

MATCH_DAYS, MATCH_MOST = 1, 5   # (§5.3) a day either side, with the same provider or place; offers listed at most
NO_VISIT = "That visit isn't one the records have for this appointment."


def _same(a, b):
    a, b = " ".join(str(a or "").split()).casefold(), " ".join(str(b or "").split()).casefold()
    return bool(a) and a == b


def match_visit(data, appt, today, day_of=summary._day):
    """(§5.3) The visits in the records a past appointment may have been, offered, never set (the person says): a visit
    (not hidden) on its day, or MATCH_DAYS either side with the same provider or place (its details' who or where);
    the same day first, then the nearest, then by time; at most MATCH_MOST. None before its day has passed.
    -> [{"id", "t", "title", "who", "where"}]"""
    appt = appt if isinstance(appt, dict) else {}
    day = day_of(appt.get("t"))
    if not day or day >= today.isoformat():
        return []
    d0, details, out = datetime.date.fromisoformat(day), (data or {}).get("details") or {}, []
    for e in (data or {}).get("events") or []:
        if not isinstance(e, dict) or e.get("k") != "visit" or e.get("hidden") or _id(e) is None or not (d := day_of(e.get("t"))):
            continue
        gap, det = abs((datetime.date.fromisoformat(d) - d0).days), details.get(str(e["id"]))
        det = det if isinstance(det, dict) else {}
        if gap == 0 or (gap <= MATCH_DAYS and (_same(det.get("who"), appt.get("who")) or _same(det.get("where"), appt.get("where")))):
            out.append((gap, str(e.get("t")), e["id"], {"id": e["id"], "t": d, "title": str(e.get("title") or "Visit"),
                                                        **{k: " ".join(str(det.get(k) or "").split()) for k in ("who", "where")}}))
    return [x[3] for x in sorted(out, key=lambda x: x[:3])][:MATCH_MOST]


def _prep_body(db, pid, prep_id):
    b = next((b for r, b in _preps(db, pid) if r["id"] == prep_id), None)
    if b is None:
        raise NotHere(NO_PREP)
    return b


def offers(db, pid, prep_id, today, uid=None):
    """The visits offered for a prep's appointment (match_visit) once it's past, from the kept records (_records:
    outside a transaction, never put together); none while it's upcoming or missing. Writes nothing."""
    day = summary.days(db, uid) if uid is not None else summary._day
    shown, status = _appt(_prep_body(db, pid, prep_id).get("appt"), _live(db, pid, today, day), today, day)
    return match_visit(_records(db, pid), shown, today, day) if status == "past" else []


def _save_prep(db, pid, who, prep_id, body):
    db.execute("UPDATE visit_preps SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
               (_seal(body), who["id"], who["username"], dbm.now(), prep_id, pid))


def set_visit(db, pid, who, prep_id, visit, data, today):
    """(§5.4) The visit in the records the appointment was, as the person says: one match_visit offers now (else
    NotHere), kept as {id, t, title}; None: none. data: the records, read before the transaction (kept_records).
    False when it's that already."""
    b = _prep_body(db, pid, prep_id)
    new = None
    if visit is not None:
        x = _id(visit)
        day = summary.days(db, who["id"])
        shown, _ = _appt(b.get("appt"), _live(db, pid, today, day), today, day)
        got = next((o for o in match_visit(data or {}, shown, today, day) if o["id"] == x), None) if x is not None else None
        if got is None:
            raise NotHere(NO_VISIT)
        new = {k: got[k] for k in ("id", "t", "title")}
    if b.get("visit") == new:
        return False
    _save_prep(db, pid, who, prep_id, {**b, "visit": new})
    return True


def set_done(db, pid, who, prep_id, done):
    """(§5.4) The prep marked done (when) or not; False when it's that already."""
    b = _prep_body(db, pid, prep_id)
    if bool(b.get("done")) == done:
        return False
    _save_prep(db, pid, who, prep_id, {**b, "done": done, "done_at": dbm.now() if done else None})
    return True


CARRY_SAME = "Carry them to another visit prep."
CARRY_STATE = "Only what was marked not asked is carried."
HAS_FOLLOWUP = "That item has a follow-up already."
FU_ASKED = "A follow-up is made from a question marked asked."   # (review M4: as the page offers it)


def carry(db, pid, who, rows, to_prep, today):
    """(§5.3) Copies, in prep to_prep (None: the general one), of items marked not asked (rows: [(row, body)] of the
    prep they're in, each this person's to change: the route checks), open, carried_from their id; the originals as
    they were. One carried there already, as this person sees it, isn't copied again; each copy shared or Only me as
    its original was. Any other item, or past ITEMS_MAX: nothing copied (the route's transaction).
    -> [(kind, private)] of those copied"""
    if any((b.get("state") or "open") != "not_asked" for _, b in rows):
        raise PrepError(CARRY_STATE)
    have = {b.get("carried_from") for r, b in _items(db, pid, who["id"]) if r["prep_id"] == to_prep and isinstance(b, dict)}
    out = []
    for r, b in rows:
        if r["id"] in have:
            continue
        private = r["private_to"] is not None
        add_item(db, pid, who, to_prep, {"kind": b.get("kind"), "text": b.get("text") or "", "ref": b.get("ref"),
                                         "state": "open", "answer": "", "carried_from": r["id"]},
                 private, today=None if private else today)
        have.add(r["id"])
        out.append((b.get("kind"), private))
    return out


def followup_about(db, pid, prep_id, uid):
    """(§5.4) What a follow-up made from an item is about: the visit matched, else the appointment, else (the general
    prep) nothing."""
    if prep_id is None:
        return None
    b = _prep_body(db, pid, prep_id)
    if isinstance(b.get("visit"), dict):
        return {k: b["visit"].get(k) for k in ("id", "title", "t")}
    a = b.get("appt") if isinstance(b.get("appt"), dict) else {}
    return {"title": a.get("title") or "Appointment", "t": summary.days(db, uid)(a.get("t"))}


def set_followup(db, pid, who, iid, b, fid):
    """(§5.4) The follow-up made from an item kept on it (the link's other end: the follow-up's about)."""
    db.execute("UPDATE visit_prep_items SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
               (_seal({**b, "followup": fid}), who["id"], who["username"], dbm.now(), iid, pid))


# ---------------------------------------------------------------- writing (visit-prep 3; routes_prep.py opens the transaction)

def prep_id_of(db, pid, raw, general=True):
    """The path's prep: None for "general" (where general is allowed), else the id of one of this profile's preps
    (slice 2's note: a prep of another profile is not here, NotHere)."""
    if raw == "general" and general:
        return None
    if isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 18:
        r = db.execute("SELECT id FROM visit_preps WHERE id=? AND profile_id=?", (int(raw), pid)).fetchone()
        if r is not None:
            return r[0]
    raise NotHere(NO_PREP)


def snapshot(ident_, u):
    """An upcoming appointment as a prep keeps it: its identity, its time, title, who and where."""
    return {"ident": ident_, "t": u.get("t"), **{k: str(u.get(k) or "") for k in ("title", "who", "where")}}


def _preps(db, pid):
    """[(row, body)]: every prep of the profile, opened; a body that isn't an object passed over."""
    out = []
    for r in db.execute(f"SELECT {_PREP_COLS} FROM visit_preps WHERE profile_id=?", (pid,)).fetchall():
        r = dict(zip(_PREP_COLS.split(", "), r))
        b = _open(r["body"])
        if isinstance(b, dict):
            out.append((r, b))
    return out


def _refresh(db, pid, prep_id, live):
    """(slice 2's Ruling 3) While a prep's appointment is upcoming, its kept copy as the list has it now. Only the body:
    nobody changed the prep."""
    r = db.execute("SELECT body FROM visit_preps WHERE id=? AND profile_id=?", (prep_id, pid)).fetchone()
    b = _open(r[0]) if r is not None else None
    if not isinstance(b, dict):
        return
    old = b.get("appt") if isinstance(b.get("appt"), dict) else {}
    key = old.get("ident")
    if isinstance(key, str) and key in live and (new := snapshot(key, live[key])) != old:
        db.execute("UPDATE visit_preps SET body=? WHERE id=? AND profile_id=?", (_seal({**b, "appt": new}), prep_id, pid))


def make(db, pid, who, appt_ident, today, refresh=True):
    """(prep id, made): the prep of one of the records' upcoming appointments, made once (the one there, refreshed
    unless refresh is False: a viewer's ask, which changes nothing others see)."""
    live = _live(db, pid, today, summary.days(db, who["id"]))
    if not isinstance(appt_ident, str) or appt_ident not in live:
        raise NotHere(NO_APPT)
    for r, b in _preps(db, pid):
        if isinstance(b.get("appt"), dict) and b["appt"].get("ident") == appt_ident:
            if refresh:
                _refresh(db, pid, r["id"], live)
            return r["id"], False
    if db.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (pid,)).fetchone()[0] >= PREPS_MAX:
        raise PrepError(PREPS_SAID)
    body = _seal({"appt": snapshot(appt_ident, live[appt_ident]), "visit": None, "done": False})
    return db.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                      (pid, body, who["id"], who["username"], dbm.now())).lastrowid, True


def move(db, pid, who, prep_id, appt_ident, today):
    """A prep moved to another of the upcoming appointments (one no other prep has); False when it is already that
    one's: nothing changed (Ruling 10)."""
    live = _live(db, pid, today, summary.days(db, who["id"]))
    if not isinstance(appt_ident, str) or appt_ident not in live:
        raise NotHere(NO_APPT)
    mine = None
    for r, b in _preps(db, pid):
        if r["id"] == prep_id:
            mine = b
        elif isinstance(b.get("appt"), dict) and b["appt"].get("ident") == appt_ident:
            raise Taken(SAME_APPT)
    if mine is None:
        raise NotHere(NO_PREP)
    if isinstance(mine.get("appt"), dict) and mine["appt"].get("ident") == appt_ident:
        return False
    db.execute("UPDATE visit_preps SET body=?, changed_by=?, changed_name=?, changed=? WHERE id=? AND profile_id=?",
               (_seal({**mine, "appt": snapshot(appt_ident, live[appt_ident])}), who["id"], who["username"], dbm.now(), prep_id, pid))
    return True


def _next_position(db, pid, prep_id):
    return db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM visit_prep_items WHERE profile_id=? AND prep_id IS ?",
                      (pid, prep_id)).fetchone()[0]


def remove_prep(db, pid, uid, role, prep_id):
    """A prep removed with its shared items and the remover's own (Ruling 6): anyone else's private items in it move
    to the general prep, theirs still. An editor can't while it holds a shared item someone else wrote (Ruling 2)."""
    if role != "owner" and db.execute("""SELECT 1 FROM visit_prep_items WHERE profile_id=? AND prep_id=? AND private_to IS NULL
                                         AND created_by IS NOT ? LIMIT 1""", (pid, prep_id, uid)).fetchone():
        raise PermissionError(OWNER_ONLY)
    theirs = [r[0] for r in db.execute("""SELECT id FROM visit_prep_items WHERE profile_id=? AND prep_id=? AND private_to IS NOT NULL
                                          AND private_to != ? ORDER BY position, id""", (pid, prep_id, uid))]
    start = _next_position(db, pid, None)
    for n, x in enumerate(theirs):   # (Ruling 6) another person's private items stay theirs, in the general prep
        db.execute("UPDATE visit_prep_items SET prep_id=NULL, position=? WHERE id=?", (start + n, x))
    db.execute("DELETE FROM visit_preps WHERE id=? AND profile_id=?", (prep_id, pid))   # its shared items and the remover's own go with it


def only_me(db, pid, uid, role):
    """(Ruling 3, decision 11) Whether a new item of this person's is "Only me" unless they say: always a viewer's;
    an owner's or editor's where, of an item that could be theirs (written by them, or by a writer that can't be read),
    the mark can't be read, or, of one they see, the writer, prep or profile; else as their newest item on this profile
    is, shared with none yet."""
    if role == "viewer":
        return True
    where, args = _visible(uid)
    mark, writer, prep, profile = (f"typeof({c}) NOT IN ('integer', 'null')"
                                   for c in ("private_to", "created_by", "prep_id", "profile_id"))
    if db.execute(f"""SELECT 1 FROM visit_prep_items WHERE (profile_id=? OR {profile})
                      AND (created_by=? OR {writer}) AND ({mark} OR ({where} AND ({writer} OR {prep} OR {profile}))) LIMIT 1""",
                  (pid, uid, *args)).fetchone():
        return True
    r = db.execute("SELECT private_to FROM visit_prep_items WHERE profile_id=? AND created_by=? ORDER BY id DESC LIMIT 1",
                   (pid, uid)).fetchone()
    return r is not None and r[0] is not None


def log_detail(change, kind, private=None):
    """An activity entry's detail: what was done to what kind of item, and whether it is private; never its words."""
    return {"change": change, "kind": kind, **({"private": bool(private)} if private is not None else {})}


def view(db, pid, uid, role, today, data=None, results=True):
    """What every route replies: the caller's role, their default visibility and the visit prep as they see it. data:
    the records when the route read them already (kept_records: a prep's write changes none of them). results False:
    "light" (preps': its results' references unread, for counts only)."""
    return {"role": role, "only_me": only_me(db, pid, uid, role), **preps(db, pid, uid, today, data=data, results=results),
            **({} if results else {"light": True})}


def _text(kind, v):
    """An item's words, trimmed at their ends (lines inside kept): a question or note must have some, a reference's
    may be empty; at most TEXT_MAX characters."""
    v = str(v or "").strip()
    if len(v) > TEXT_MAX:
        raise PrepError(f"The {kind} is too long (at most {TEXT_MAX:,} characters)." if kind in ("question", "note")
                        else f"What you wrote about it is too long (at most {TEXT_MAX:,} characters).")
    if not v and kind in ("question", "note"):
        raise PrepError(f"Write the {kind} first.")
    return v


def _answer(v):
    v = str(v or "").strip()
    if len(v) > ANSWER_MAX:
        raise PrepError(f"The answer is too long (at most {ANSWER_MAX:,} characters).")
    return v


def _state(v):
    if v not in STATES:
        raise PrepError(STATE_SAID)
    return v


def _ref(db, pid, uid, kind, ref, data=None):
    """A reference item's reference, only the keys it has, checked against this profile's records (§6: another
    profile's record, or one not there, is NotHere); a typed item's is None, whatever was sent. data: the records as the
    route read them before its transaction (kept_records), else read here (_records)."""
    if kind not in REFS:
        return None
    ref = _ref_shape(kind, ref)
    probe = {"kind": kind, "ref": ref}
    if kind == "result" and data is None:
        data = _records(db, pid)
    _resolve(db, pid, uid, data, [probe])
    if probe["target"] is None:
        raise NotHere(NO_RECORD)
    if kind == "result":   # one whose date was fixed: the day it was imported with, so the item can say if that changes (_gone)
        ref.pop("was", None)
        if was := next((w for (name, t), w in _moved(data).items() if name == ref["name"] and t[:10] == ref["d"] and w != ref["d"]), None):
            ref["was"] = was
    return ref


def _ref_shape(kind, ref):
    """(visit-prep 8) A reference item's reference, only the keys it has, its shape checked (PrepError), never against
    the records: _ref's pure half, which an export's check (from_export) needs without a database."""
    if kind in ("journal", "followup"):
        x = _id(ref)
        if x is None or not 0 < x < 2 ** 63:   # (an id SQLite can hold: a bigger number would fail the read)
            raise PrepError(REF_SAID)
        return {"id": x}
    r = ref if isinstance(ref, dict) else {}
    name, unit, d = r.get("name"), r.get("unit"), r.get("d")
    if not (isinstance(name, str) and 1 <= len(name) <= 200 and isinstance(unit, str) and len(unit) <= 50
            and isinstance(d, str) and _DAY.fullmatch(d)):
        raise PrepError(REF_SAID)
    was = r.get("was")   # (the day its result was imported with: _ref)
    return {"name": name, "unit": unit, "d": d, **({"words": True} if r.get("words") is True else {}),   # (#1236: given in words)
            **({"was": was} if isinstance(was, str) and _DAY.fullmatch(was) else {})}


def kept_records(db, pid):
    """(visit-prep 6 review) The kept records (records.served), for a result's reference to be checked against: read by
    the route before its transaction, once per request, so a write never puts the records together while it holds the
    write lock (half a second on ten years' records, once per result ticked in Add from since the last visit)."""
    assert not db.in_transaction, "read before the transaction"
    return _records(db, pid)


def check_item(db, pid, uid, f, data=None):
    """A new item's body from what was sent (kind, text, ref, state, answer), or PrepError / NotHere in plain words.
    data: the records a result's reference is checked against (kept_records), else read as it's checked."""
    kind = f.get("kind")
    if kind not in KINDS:
        raise PrepError(KIND_SAID)
    out = {"kind": kind, "text": _text(kind, f.get("text")), "ref": _ref(db, pid, uid, kind, f.get("ref"), data),
           "state": _state(f.get("state") or "open"), "answer": _answer(f.get("answer"))}
    from . import followups   # (here: followups imports calendar, which imports this module)
    fu = _id({"id": f.get("followup")})   # (visit-prep 7) an Undo's links: its follow-up, kept while it's this profile's
    if fu is not None and 0 < fu < 2 ** 63 and followups.get(db, pid, fu):
        out["followup"] = fu
    cf = _id({"id": f.get("carried_from")})   # and the item it was carried from, only while this person sees it (review M3, N1)
    if cf is not None and 0 < cf < 2 ** 63 and _may_carry_from(db, pid, uid, cf):
        out["carried_from"] = cf
    return out


def _may_carry_from(db, pid, uid, iid):
    """(review M3, N1) Whether an Undo's carried_from may name item iid: only an item of this profile this person sees
    (_visible). Anything else is dropped alike, one removed since included, so the reply never tells an id that's gone
    from one that's another person's Only me item, or another profile's (an Undo whose original went loses the link)."""
    where, args = _visible(uid)
    return db.execute(f"SELECT 1 FROM visit_prep_items WHERE id=? AND profile_id=? AND {where}", (iid, pid, *args)).fetchone() is not None


def add_item(db, pid, who, prep_id, body, private, at=None, today=None):
    """A checked item (check_item) added last to the prep (None: the general one), or at place `at` of this person's
    list (an Undo); private: only its writer's. The prep's appointment refreshed while upcoming (Ruling 9), given today
    (the routes give none for a private item: it changes nothing anyone else sees, the prep's rev neither)."""
    where, args = _visible(who["id"])
    if db.execute(f"SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=? AND prep_id IS ? AND {where}",
                  (pid, prep_id, *args)).fetchone()[0] >= ITEMS_MAX:   # as the writer sees it (Ruling 4)
        raise PrepError(ITEMS_SAID)
    iid = db.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                        VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                     (prep_id, pid, who["id"] if private else None, _next_position(db, pid, prep_id), _seal(body),
                      who["id"], who["username"], dbm.now())).lastrowid
    if at is not None:
        _place(db, pid, who["id"], prep_id, iid, at)
    if prep_id is not None and today:
        _refresh(db, pid, prep_id, _live(db, pid, today, summary.days(db, who["id"])))
    return iid


def _place(db, pid, uid, prep_id, iid, index):
    """Item iid to place index in this person's own list of the prep; everyone else's order unchanged (only it moves).
    False, with nothing written, when that's its place in their list already."""
    order = [r[0] for r in db.execute("SELECT id FROM visit_prep_items WHERE profile_id=? AND prep_id IS ? ORDER BY position, id",
                                      (pid, prep_id))]   # ids only (Ruling 4): others' items kept where they are
    where, args = _visible(uid)
    seen = [r[0] for r in db.execute(f"""SELECT id FROM visit_prep_items WHERE profile_id=? AND prep_id IS ? AND {where}
                                         ORDER BY position, id""", (pid, prep_id, *args))]
    was = seen.index(iid)
    del seen[was]
    index = max(0, min(index, len(seen)))
    if index == was:
        return False
    order.remove(iid)
    at = order.index(seen[index]) if index < len(seen) else (order.index(seen[-1]) + 1 if seen else len(order))
    order.insert(at, iid)
    for n, x in enumerate(order):
        db.execute("UPDATE visit_prep_items SET position=? WHERE id=?", (n, x))
    return True


def _draft_row(db, pid, uid):
    """(row, text) of this person's moved draft in the general prep, or None."""
    for r in db.execute(f"SELECT {_ITEM_COLS} FROM visit_prep_items WHERE profile_id=? AND prep_id IS NULL AND private_to=?",
                        (pid, uid)).fetchall():
        r = dict(zip(_ITEM_COLS.split(", "), r))
        b = _open(r["body"])
        if isinstance(b, str):
            return r, b
    return None


def draft_rev(db, pid, uid, iid):
    """The rev of this person's draft line iid (< 0), or None: not theirs, or not there."""
    got = _draft_row(db, pid, uid)
    return stale.rev(got[0]) if got and any(i["id"] == iid for i in _draft_items(got[0], got[1], uid)) else None


def was_draft(db, pid, uid, iid):
    """Whether iid (< 0) was a line of this person's moved draft that's been written out as items since (another of
    their pages changed it first): its first line's row, now an item of theirs in the general prep."""
    rid = (-iid - 1) // DRAFT_STEP
    if not 0 < rid < 2 ** 63:   # (an id SQLite can hold)
        return False
    r = db.execute("SELECT body FROM visit_prep_items WHERE id=? AND profile_id=? AND prep_id IS NULL AND private_to=?",
                   (rid, pid, uid)).fetchone()
    return bool(r) and isinstance(_open(r[0]), dict)


def unfold(db, pid, who):
    """(PREP-2's draft, on its writer's first write to the general prep) its lines written as question items: line 0
    in the draft's own row, the rest after it, its writer, time and Only me kept; the general prep's order renumbered,
    everyone else's kept. No bounds: nothing of a draft is lost (Ruling 5). -> {line's id: item id}"""
    got = _draft_row(db, pid, who["id"])
    if not got:
        return {}
    r, text = got
    lines = _draft_items(r, text, who["id"])
    if not lines:
        db.execute("DELETE FROM visit_prep_items WHERE id=?", (r["id"],))
        return {}
    body = lambda q: _seal({"kind": "question", "text": q, "ref": None, "state": "open", "answer": ""})   # noqa: E731
    ids = {lines[0]["id"]: r["id"]}
    db.execute("UPDATE visit_prep_items SET body=? WHERE id=?", (body(lines[0]["text"]), r["id"]))
    for i in lines[1:]:
        ids[i["id"]] = db.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by,
                                     created_name, created) VALUES(NULL, ?, ?, ?, ?, ?, ?, ?)""",
                                  (pid, r["private_to"], r["position"], body(i["text"]), r["created_by"], r["created_name"],
                                   r["created"])).lastrowid
    # (the new rows share the draft's position with higher ids: ORDER BY position, id puts them right after it)
    order = [x[0] for x in db.execute("SELECT id FROM visit_prep_items WHERE profile_id=? AND prep_id IS NULL ORDER BY position, id", (pid,))]
    for n, x in enumerate(order):
        db.execute("UPDATE visit_prep_items SET position=? WHERE id=?", (n, x))
    return ids


def get_item(db, pid, uid, prep_id, iid):
    """(row, body) of item iid in this prep (None: the general one), if this person may see it (_visible); else None,
    another person's private item as one that isn't there."""
    if not (isinstance(iid, int) and 0 < iid < 2 ** 63):   # (an id SQLite can hold)
        return None
    where, args = _visible(uid)
    r = db.execute(f"SELECT {_ITEM_COLS} FROM visit_prep_items WHERE id=? AND profile_id=? AND prep_id IS ? AND {where}",
                   (iid, pid, prep_id, *args)).fetchone()
    if r is None:
        return None
    r = dict(zip(_ITEM_COLS.split(", "), r))
    b = _open(r["body"])
    return (r, b) if isinstance(b, dict) else None


def change_item(db, pid, who, prep_id, iid, row, b, fields):
    """An item's words, state, answer, visibility (private: True, its writer's only; False, shared) or place in this
    person's list (position) changed, as fields has them. "asked" when its state changed, "change" when anything
    else did (moved included), None when nothing did."""
    old = {**b, "state": b.get("state") or "open", "answer": b.get("answer") or ""}
    new = {**old}
    if "text" in fields:
        new["text"] = _text(b.get("kind"), fields["text"])
    if "answer" in fields:
        new["answer"] = _answer(fields["answer"])
    if "state" in fields:
        new["state"] = _state(fields["state"])
    to = who["id"] if fields.get("private") is True else None if fields.get("private") is False else row["private_to"]
    changed = new != old or to != row["private_to"]
    if changed:
        db.execute("""UPDATE visit_prep_items SET body=?, private_to=?, changed_by=?, changed_name=?, changed=?
                      WHERE id=? AND profile_id=?""", (_seal(new), to, who["id"], who["username"], dbm.now(), iid, pid))
    if "position" in fields:
        changed = _place(db, pid, who["id"], prep_id, iid, fields["position"]) or changed
    return "asked" if new["state"] != old["state"] else "change" if changed else None


def remove_item(db, pid, uid, prep_id, iid, row, b):
    """An item removed; what POST takes to put it back where it was in this person's list (an Undo)."""
    where, args = _visible(uid)
    seen = [r[0] for r in db.execute(f"SELECT id FROM visit_prep_items WHERE profile_id=? AND prep_id IS ? AND {where} ORDER BY position, id",
                                     (pid, prep_id, *args))]
    removed = {"kind": b.get("kind"), "text": b.get("text") or "", "ref": b.get("ref"), "state": b.get("state") or "open",
               "answer": b.get("answer") or "", "private": row["private_to"] is not None, "position": seen.index(iid),
               **({"followup": b["followup"]} if b.get("followup") else {}),
               **({"carried_from": b["carried_from"]} if b.get("carried_from") else {})}   # (visit-prep 7: an Undo keeps them)
    db.execute("DELETE FROM visit_prep_items WHERE id=? AND profile_id=?", (iid, pid))
    return removed


# ---------------------------------------------------------------- export and restore (visit-prep 8)

EXPORT_PREPS = (f"The export has {{n:,}} visit preps, and a profile keeps at most {PREPS_MAX} visit preps. Remove some in the "
                "profile it came from, then export it again.")
EXPORT_APPT = "its appointment isn't one Sanguity keeps"
EXPORT_VISIT = "the visit it was matched to isn't one Sanguity keeps"
EXPORT_DONE = "it doesn't say whether it's done"
EXPORT_SHAPE = "it isn't a visit prep Sanguity writes"
EXPORT_ITEM = ("id", "kind", "text", "ref", "state", "answer", "followup", "carried_from", "by", "at", "changed", "changed_by")
_NAME_MAX, _IDENT_MAX, _SHOWN_MAX = 200, 4000, 200


def for_export(db, pid, uid):
    """(§5.7) What an export holds of the visit prep, as uid sees it: (shared, own).
    shared: every prep, [{"appt", "visit" ({t, title}: the visit's id is this install's), "done", "done_at", "by", "at",
    "changed", "changed_by", "items"}], each with its shared items, the general prep first ({"appt": None, "items"}) when
    it has any. own: uid's own Only me items, [{"appt_ident" (None: the general prep), "items"}], a moved draft's lines
    as questions (_draft_items); never anyone else's (_visible), none without an account. Reads only the prep tables."""
    shared, own = {}, {}
    for r, b in _items(db, pid, uid):
        if r["private_to"] is not None and (uid is None or r["private_to"] != uid):
            continue   # (never reached: _visible) another's is never exported
        if isinstance(b, str):
            if r["prep_id"] is None and r["private_to"] is not None:
                own.setdefault(None, []).extend({k: i[k] for k in EXPORT_ITEM} for i in _draft_items(r, b, uid))
            continue
        i = _item(r, b, uid)
        (own if r["private_to"] is not None else shared).setdefault(r["prep_id"], []).append({k: i[k] for k in EXPORT_ITEM})
    out, idents = [], {None: None}
    if shared.get(None):
        out.append({"appt": None, "items": shared[None]})
    for r, b in _preps(db, pid):
        appt = b.get("appt") if isinstance(b.get("appt"), dict) else {}
        idents[r["id"]] = appt.get("ident")
        visit = b.get("visit") if isinstance(b.get("visit"), dict) else None
        out.append({"appt": {k: appt.get(k) for k in ("ident", "t", "title", "who", "where")},
                    "visit": {k: visit.get(k) for k in ("t", "title")} if visit else None,
                    "done": bool(b.get("done")), "done_at": b.get("done_at"), "by": r["created_name"], "at": r["created"],
                    "changed": r["changed"], "changed_by": r["changed_name"], "items": shared.get(r["id"], [])})
    mine = [{"appt_ident": idents.get(k), "items": v} for k, v in own.items() if v and k in idents]
    mine.sort(key=lambda g: g["appt_ident"] is not None)
    return out, mine


def _name(v):
    return v[:_NAME_MAX] if isinstance(v, str) else None


def _export_item(x):
    if not isinstance(x, dict):
        raise PrepError(EXPORT_SHAPE)
    kind = x.get("kind")
    if kind not in KINDS:
        raise PrepError(KIND_SAID)
    ref = x.get("ref")
    return {"id": _id(x), "kind": kind, "text": _text(kind, x.get("text")),
            # (Ruling 3) a reference dropped before (None) is kept as it is: it reads "No longer in the records"
            "ref": None if kind not in REFS or ref is None else _ref_shape(kind, ref),
            "state": _state(x.get("state") or "open"), "answer": _answer(x.get("answer")),
            "followup": _id({"id": x.get("followup")}), "carried_from": _id({"id": x.get("carried_from")}),
            "by": _name(x.get("by")) or "", "at": clock.stamp(x.get("at")), "changed": clock.stamp(x.get("changed")),
            "changed_by": _name(x.get("changed_by"))}


def _export_items(x):
    """(fix round 1, I1) No count of its own: a prep can hold past ITEMS_MAX in the app (a prep removed moves others'
    private items into the general prep, a moved draft unfolds, an item made shared), and an export Sanguity wrote always
    loads back. What bounds it is the file's: the import page reads data.json and prep/only-me.json within JSON_MEMORY
    (importers.common.load_json, #1186), the command line an archive within export.MAX_BYTES."""
    items = x.get("items") if "items" in x else []
    if not isinstance(items, list):
        raise PrepError(EXPORT_SHAPE)
    return [_export_item(i) for i in items]


def _shown(v):
    return v is None or isinstance(v, str) and len(v) <= _SHOWN_MAX


def from_export(x):
    """An export's prep (data.json "prep"), checked: {"appt", "visit", "done", "done_at", "by", "at", "changed",
    "changed_by", "items"}, or PrepError in plain words. Needs no database (export.check_parts)."""
    if not isinstance(x, dict):
        raise PrepError(EXPORT_SHAPE)
    appt = x.get("appt")
    if appt is not None:
        if not (isinstance(appt, dict) and isinstance(appt.get("ident"), str) and 0 < len(appt["ident"]) <= _IDENT_MAX
                and all(_shown(appt.get(k)) for k in ("t", "title", "who", "where"))):
            raise PrepError(EXPORT_APPT)
        appt = {"ident": appt["ident"], "t": appt.get("t"), **{k: appt.get(k) or "" for k in ("title", "who", "where")}}
    visit = x.get("visit")
    if visit is not None:
        if not (isinstance(visit, dict) and isinstance(visit.get("t"), str) and _DAY.fullmatch(visit["t"])
                and isinstance(visit.get("title"), str) and len(visit["title"]) <= _SHOWN_MAX):
            raise PrepError(EXPORT_VISIT)
        visit = {"t": visit["t"], "title": visit["title"]}
    done = x.get("done", False)
    if not isinstance(done, bool):
        raise PrepError(EXPORT_DONE)
    return {"appt": appt, "visit": visit, "done": done, "done_at": clock.stamp(x.get("done_at")) if done else None,
            "by": _name(x.get("by")) or "", "at": clock.stamp(x.get("at")), "changed": clock.stamp(x.get("changed")),
            "changed_by": _name(x.get("changed_by")), "items": _export_items(x)}


def own_from_export(x):
    """One group of an export's prep/only-me.json, checked: {"appt_ident" (None: the general prep), "items"}."""
    if not isinstance(x, dict) or not isinstance(x.get("items"), list):   # (as for_export writes every group: its items)
        raise PrepError(EXPORT_SHAPE)
    a = x.get("appt_ident")
    if a is not None and not (isinstance(a, str) and 0 < len(a) <= _IDENT_MAX):
        raise PrepError(EXPORT_APPT)
    return {"appt_ident": a, "items": _export_items(x)}


def own_groups(own):
    """(visit-prep 8) An uploaded export's prep/only-me.json, parsed, as restore takes it: (its groups that can be loaded,
    own_from_export's; how many can't). One person's own file never fails an import (fix round 1, I2): not the list an
    export writes, the whole file is one that can't."""
    out, left = [], 0
    for x in own if isinstance(own, list) else [None]:
        try:
            out.append(own_from_export(x))
        except ValueError:
            left += 1
    return out, left


def restore(db, pid, preps_, own, owner, idmap):
    """(§5.7) An export's visit prep put back into profile pid, inside the caller's transaction (export.restore).
    preps_: from_export's; own: own_from_export's, written only for owner ({"id", "username"}: the account that uploaded
    the export), never without one. A prep is found by its appointment's identity, left as the profile has it (only its
    missing items added), else made, by nobody here (created_name: the export's). An item one owner sees here already
    (_visible), made by the same person at the same moment, is "here" (each found once: a second load adds nothing).
    References: a journal entry's or follow-up's, and an item's follow-up, through idmap (export.restore's: the export's
    id -> this profile's), else dropped; a result's as it is; carried_from among the items of this load, else dropped.
    Own items whose appointment has no prep go to the general prep. Nothing is refused for the limits (fix round 1, I1: an
    export Sanguity wrote always loads back, nothing of it lost): a prep the profile has no room for (PREPS_MAX) puts its
    items in the general prep, and a prep may end above ITEMS_MAX, as a prep removed can leave the general prep (adding
    is refused there until it's under it again). Of the items made by one person at one moment, one of the same kind
    and words is found first (review M3: a carry's copies made in one second). Past ALL_ITEMS_MOST in the profile,
    as the one it's written for sees them (never others' Only me ones, re-review 2 A), the rest is left out, counted
    (re-review N1): the shared ones before the own. -> {"prep",
    "prepOwn", "here"}, with "prepLeft" and "prepOwn_room" when some was left out"""
    uid = owner["id"] if owner else None
    n = {"prep": 0, "prepOwn": 0, "here": 0, "prepLeft": 0, "prepOwn_room": 0}
    # (re-review 2, A) the room as each reader's own count sees it, never others' Only me items (Ruling 4): the shared
    # items' for a shared one, the shared and owner's own for an own one; each written lowers the rooms it's in
    room = {"shared": ALL_ITEMS_MOST - db.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=? AND private_to IS NULL",
                                                  (pid,)).fetchone()[0],
            "own": ALL_ITEMS_MOST - db.execute("SELECT COUNT(*) FROM visit_prep_items WHERE profile_id=? AND (private_to IS NULL OR private_to=?)",
                                               (pid, uid)).fetchone()[0]}
    made = {}
    for r, b in _items(db, pid, uid):
        for d in (_draft_items(r, b, uid) if isinstance(b, str) else ({"kind": b.get("kind"), "text": b.get("text") or ""},)):
            made.setdefault((r["created"], r["created_name"] or ""), []).append((r["id"], d["kind"], d["text"]))
    ids = {}   # the export's item id -> the id here (written or found): carried_from's
    carried = []   # (id here, the export's carried_from)
    have = {}
    for r, b in _preps(db, pid):
        a = b.get("appt") if isinstance(b.get("appt"), dict) else {}
        if isinstance(a.get("ident"), str):
            have.setdefault(a["ident"], r["id"])

    def put(prep_id, items, private, count):
        for i in items:
            found = made.get((i["at"], i["by"])) if i["at"] is not None else None
            if found:
                k = next((k for k, (_, kind, text) in enumerate(found) if kind == i["kind"] and text == i["text"]), 0)
                x = found.pop(k)[0]
                if i["id"] is not None:
                    ids.setdefault(i["id"], x)
                n["here"] += 1
                continue
            if room["own" if private else "shared"] <= 0:
                n["prepLeft" if count == "prep" else "prepOwn_room"] += 1
                continue
            room["own"] -= 1
            if not private:
                room["shared"] -= 1
            ref = i["ref"]
            if i["kind"] in ("journal", "followup") and ref is not None:
                ref = {"id": idmap[(i["kind"], ref["id"])]} if (i["kind"], ref["id"]) in idmap else None
            body = {"kind": i["kind"], "text": i["text"], "ref": ref, "state": i["state"], "answer": i["answer"]}
            if i["followup"] is not None and ("followup", i["followup"]) in idmap:
                body["followup"] = idmap[("followup", i["followup"])]
            x = db.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name,
                              created, changed_by, changed_name, changed) VALUES(?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
                           (prep_id, pid, uid if private else None, _next_position(db, pid, prep_id), _seal(body),
                            uid if private else None, i["by"], i["at"] if i["at"] is not None else dbm.now(),
                            i["changed_by"], i["changed"])).lastrowid
            if i["id"] is not None:
                ids.setdefault(i["id"], x)
            if i["carried_from"] is not None:
                carried.append((x, body, i["carried_from"]))
            n[count] += 1

    for p in preps_:
        prep_id = None
        if p["appt"] is not None:
            prep_id = have.get(p["appt"]["ident"])
            if prep_id is None and db.execute("SELECT COUNT(*) FROM visit_preps WHERE profile_id=?", (pid,)).fetchone()[0] < PREPS_MAX:
                prep_id = db.execute("""INSERT INTO visit_preps(profile_id, body, created_by, created_name, created, changed_by,
                                        changed_name, changed) VALUES(?, ?, NULL, ?, ?, NULL, ?, ?)""",
                                     (pid, _seal({"appt": p["appt"], "visit": p["visit"], "done": p["done"], "done_at": p["done_at"]}),
                                      p["by"], p["at"] if p["at"] is not None else dbm.now(), p["changed_by"], p["changed"])).lastrowid
                have[p["appt"]["ident"]] = prep_id
        put(prep_id, p["items"], False, "prep")
    for g in own if owner else ():
        put(have.get(g["appt_ident"]) if g["appt_ident"] is not None else None, g["items"], True, "prepOwn")
    for x, body, old in carried:   # (Ruling 3) among this load's items, else dropped
        if old in ids and ids[old] != x:
            db.execute("UPDATE visit_prep_items SET body=? WHERE id=?", (_seal({**body, "carried_from": ids[old]}), x))
    return {k: v for k, v in n.items() if v or k in ("prep", "prepOwn", "here")}   # (what was left out, only when some was)
