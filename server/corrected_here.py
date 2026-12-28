"""Which of the corrections an uploaded Sanguity export brings change records the profile has, for the import's review to
name before it's saved (jobs._report's "corrects"); the export's changes to medications and their supply settings too.

Each is found as it would be once saved: an edit by the key of its record (edits.keys_of, and what a lab event held, #937),
a fixed date and a same-result link by the result's point key, a re-filed lab by its key, name and unit, a unit choice by
its test and unit, a Costs mark by its payment's or claim's key, a medication's change by its grouping key, as the
records will have it then (_meds). Whether the file holds the record too makes no difference. Not named: one the profile
already has a correction of the same kind for (export.restore leaves that as it is), one of a record that isn't shown now
(hidden, or merged into another), or one that says what the record says already. A category rule counts once, however many
entries it moves.

schedules() says apart which medications' schedules end by anything the file brings (jobs._report's "schedules", #2139).
"""
import collections, json
from datetime import timedelta

from . import bidi, calendar, clock, crypto, crossmatch, edits, export, kinds, labmap, med_log, med_reminders, med_supply, medications, oop, unitchoices, units

NAMED = 5            # as many as the review names; the rest are counted
TITLE_MAX = 120      # of a title in the review's line
# what takes most away first, so a long file's few that hide or merge records are among those named
ORDER = ("med_hide", "med_stop", "med_status", "med_again", "med_change", "med_supply", "unit_alias", "unit_apart", "hide", "merge", "same",
         "date", "result_day", edits.RULE, "kind", "not_stay", "rename", "refiled", "mark")


def _said(title):
    """A title for the review's line: on one line, no direction controls (it's put in a sentence), not too long."""
    text = " ".join(bidi.strip(str(title or "")).split())
    return text[:TITLE_MAX - 1] + "…" if len(text) > TITLE_MAX else text


def _time(t):
    """A record's or correction's time, whole: the page says its day in the person's zone."""
    return str(t)[:40] if t else None


def _title(title):
    """As a category rule compares titles (edits.apply)."""
    return str(title or "").strip().casefold()


class _Events:
    """The events of a set of records, by the keys an edit finds them by."""
    def __init__(self, data):
        self.details = data.get("details") if isinstance(data.get("details"), dict) else {}
        self.by_key = collections.defaultdict(list)
        for e in data.get("events") or []:
            if isinstance(e, dict):
                for k in edits.keys_of(e):
                    self.by_key[k].append(e)

    def held(self, e):
        return edits.holds(e.get("k"), self.details.get(str(e.get("id"))), lambda i: self.details.get(str(i)))

    def found(self, key, held):
        return [e for e in self.by_key.get(key, ()) if held is None or held & self.held(e)]


def _points(labs):
    """{point key: (the series' name, its time)} of the results in labs."""
    return {crossmatch.point_key(s, p): (s.get("name"), p[0]) for s in labs or [] if isinstance(s, dict)
            for field in ("pts", "txt") for p in s.get(field) or [] if isinstance(p, list) and p}


def _payments(data):
    pays = data["outOfPocket"].get("payments") if isinstance(data.get("outOfPocket"), dict) else None
    return {oop.payment_key(p): p for p in pays or [] if isinstance(p, dict)}


def found(db, pid, data, dups=None):
    """{"n": how many, "items": the first NAMED} of data's (an export's data.json, checked) corrections that change records
    of profile pid, or None. dups: what the profile has of the file's records (preview.find). An item: {"do": one of ORDER,
    "title", "t": its record's day (a medication's: the day it stopped or was started again), "to": what it becomes (a
    title, a day, a category, another record's title, a unit, a status), "unit": a unit choice's, "n": how many entries a
    rule moves}."""
    from . import records
    data = crypto.mended(data)
    got = export.check_parts(data)
    if not any(got[k] for k in ("edits", "same", "marks", "refiled", "units", "medEntries", "supply")):
        return None
    now = records.assemble(db, pid)
    if not now:
        return None
    raw = records.assemble(db, pid, raw=True) or {}
    shown = {e["id"]: e for e in now.get("events") or [] if isinstance(e, dict) and "id" in e}
    here = _Events(raw)
    out = [*_meds(db, pid, got, data, raw, now, dups), *_units(db, pid, data, got, now),
           *_edits(db, pid, data, got["edits"], here, raw, now, shown), *_same(db, pid, data, got["same"], raw),
           *_refiled(db, pid, got["refiled"]), *_marks(db, pid, got["marks"], here, raw, shown)]
    if not out:
        return None
    out.sort(key=lambda x: ORDER.index(x["do"]))
    return {"n": len(out), "items": [{k: v for k, v in x.items() if v is not None} for x in out[:NAMED]]}


def _to_be(db, pid, sent):
    """The profile's edits with those of sent (the file's) that'd be added to them, as edits.apply reads them; but for the
    ones no medication is changed by (another category, a result's day)."""
    new = export.edits_new(db, pid)
    rows = [dict(r) for r in edits._rows(db, pid)]
    top = max((r["id"] for r in rows), default=0)
    rows += [{"id": top + n, "target_key": crypto.enc(key), "action": action, "other_key": crypto.enc(other) if other else None,
              "value": edits._enc(value), "at": None, "created_by": None, "username": None}
             for n, (_, (action, key, other, value, _)) in enumerate(sent, 1) if new(action, key, other, value)]
    return [r for r in rows if r["action"] not in ("kind", edits.RULE, "result_day")]


def _ids(m):
    return [i for s in m.get("spans") or [] for i in s.get("ids") or []] + [f["id"] for f in m.get("fills") or []]


def _laid_out(db, pid, raw, rows, updated, more=()):
    """The records' medications by key (medications.history) with the edits in rows, and the records in updated ({id: (its
    body, details)}) as they'd be. more: [(event, its details)] of records that aren't here yet."""
    kept = [e for e in raw.get("events") or [] if isinstance(e, dict) and e.get("k") not in edits.LAB_KINDS]
    data = {"events": [{**(updated[e["id"]][0] if e["id"] in updated else e), "id": e["id"], "imp": e.get("imp")} for e in kept],
            "details": {i: d for e in kept if (i := str(e["id"])) and (
                d := updated[e["id"]][1] if e["id"] in updated else (raw.get("details") or {}).get(i)) is not None}}
    for e, d in more:
        data["events"].append(e)
        if d is not None:
            data["details"][str(e["id"])] = d
    return {m["key"]: m for m in medications.history(edits.apply(db, pid, json.loads(json.dumps(data)), rows))}


def _meds(db, pid, got, data, raw, now, dups):
    """The changes to medications, and their supply settings, that reach one here once the export is saved: its own, each
    kept by a key (export.rekey), and one here already that a new name has reach another. A medication is found by its key
    as the records will have it: with the corrections the file brings (_to_be), and the records it updates in place
    (dups: preview.find's), whether those are updated or ticked to leave as they are."""
    mine, supply = [b for _, b in medications._rows(db, pid) if not b.get("own")], [b for _, b in med_supply._rows(db, pid)]
    if not (got["medEntries"] or got["supply"] or mine or supply):
        return []
    rows = _to_be(db, pid, got["edits"])
    export.rekey(db, pid, data, got, rows)
    updated = {i: (body, d) for x in (((dups or {}).get("changed") or {}).get("rows") or {}).values() for i, body, d, *_ in x}
    before = {m["key"]: m for m in medications.with_entries(medications.history(now), [{**r, "hidden": False} for r in medications.listing(db, pid)])[0]}
    of = {i: k for k, m in before.items() for i in _ids(m)}

    def both(here, sent, field):   # (whether it's new, a row's body): what's here, and what export.restore adds to it
        have, out = {b.get(field) for b in here}, [(False, b) for b in here]
        for b in sent:
            if b[field] not in have:
                have.add(b[field])
                out.append((True, b))
        return out
    entries = both(mine, [b for _, b in got["medEntries"] if not b.get("own")], "key")
    left = _laid_out(db, pid, raw, rows, {})
    then = _laid_out(db, pid, raw, rows, updated) if updated else left
    where = {i: k for k, m in then.items() for i in _ids(m)}
    # (as medications.follow has them: with their changes)
    left = {m["key"]: m for m in medications.with_entries(list(left.values()), [{**b, "own": False, "hidden": False} for _, b in entries])[0]} if updated else left

    def reached(all_, field):   # (a row's body, the keys here of the medications it newly reaches)
        # a row goes with its medication when an update in place gives that another key (preview.change, medications.follow)
        to = {n: k for n, (_, b) in enumerate(all_) if (m := left.get(b.get(field))) and (k := where.get(medications._newest(m))) not in (None, m["key"])}
        moved = {r["id"]: k for r, _, _, k in medications._plan([({"id": n}, b) for n, (_, b) in enumerate(all_)], field, to)}
        for n, (new, b) in enumerate(all_):
            key = b.get(field)
            hits = [of[i] for m in (left.get(key), then.get(moved.get(n, key))) if m for i in _ids(m) if i in of]
            if before.get(key, {}).get("own"):
                hits.append(key)
            for k in dict.fromkeys(hits):
                if new or k != key:   # (one here: on its own medication already)
                    yield b, k

    out, seen = [], set()

    def add(do, key, t=None, to=None):
        if (do, key) not in seen:
            seen.add((do, key))
            out.append({"do": do, "title": _said(before[key]["name"]), "t": _time(t), "to": _said(to) or None})

    for b, key in reached(entries, "key"):
        ch, again = medications.differs(medications.listed(before[key]), {k: b[k] for k in medications.FIELDS if k in b}), b.get("again") or []
        if b.get("hidden"):
            add("med_hide", key)
        elif again:
            add("med_stop" if again[-1].get("to") else "med_again", key, again[-1].get("to") or again[-1]["from"])
        elif ch.get("stop") or medications._stopped(ch.get("status") or ""):
            said = b.get("status") or ""   # (On hold, Completed: said as that)
            add(*(("med_stop", key, ch.get("stop")) if medications._planned(said) else ("med_status", key, ch.get("stop"), said)))
        elif ch:
            add("med_change", key, to=ch.get("name"))
    for _, key in reached(both(supply, [b for _, b in got["supply"]], "med"), "med"):
        add("med_supply", key)
    return out


def _given(line, m, days):
    """Those of days a schedule line, paused or As needed as if it were neither, gives a dose on with its medication m."""
    if m is None or m.get("held"):
        return set()
    line = {**line, "paused": False, "asneeded": False, "times": ["00:00"], "amounts": [], "days": line.get("days") or med_reminders.DAYS}
    gaps = medications.gaps(m)
    if med_reminders.stopped_at(m) is not None:   # (Stopped taking pressed on its last day: nothing after that, as notifications have it)
        days = {d for d in days if d.isoformat() < m["stop"]}
    return {d for d in days if med_log.scheduled([line], d, m.get("stop"), gaps, m.get("start"), m.get("ended"), m.get("ended_by"))}


def _turns(line, m, today):
    """The days from today on that a schedule line can begin or end giving doses on with its medication m."""
    if m is None:
        return set()
    last, taken = med_reminders.ends(line, m)[0], medications.periods(m)
    ends = [last, *(b for _, b in taken), *(a for a, _ in line.get("resumed") or ())]
    days = [med_reminders.begins(line, m), *(a for a, _ in taken), *(b for _, b in line.get("resumed") or ()), *(medications._shift(x, 1) for x in ends if x)]
    return {d for x in days if x and (d := med_reminders._real(x)) and d > today}


def _ending(lines, now, then, today):
    """What becomes of the days a medication's schedule lines give doses on from today, the medication now being then: None
    where each gives one on every day it does now, else {} (none gives one any more), {"t": the last day any does}, {"from": the first
    day any does, none of them losing one from then on} or {"some": True}, any other way."""
    turns = {today, *(d for r in lines for m in (now, then) for d in _turns(r, m, today))}
    days = {x for d in turns if d <= calendar.LAST_DAY - timedelta(days=7) for n in range(-7, 7) if (x := d + timedelta(days=n)) >= today}
    lost, still = set(), set()
    for r in lines:
        gives = _given(r, then, days)
        still |= gives
        lost |= _given(r, now, days) - gives
    if not lost:
        return None
    if not still:
        return {}
    if max(still) < min(lost):
        return {"t": max(still).isoformat()}
    return {"from": min(still).isoformat()} if min(still) > max(lost) else {"some": True}


def schedules(db, pid, data, dups=None):
    """[{"title", "reminds", "to" | "t" | "from" | "some", "left"}]: each medication here whose schedule gives doses now
    that it wouldn't once all that data (an export's data.json, checked) brings is saved: its records, those it updates here,
    its corrections and its changes to medications (#2139). All of them are named, however many; undoing the import has them
    go on. What is said is right for all its lines together (_ending), whatever the cause. reminds: said of its lines that
    remind now, else of its whole schedule. to: they all end, as the medication its records are in is that one then (a
    schedule is kept by its medication's key, and export.restore leaves it there). left: what happens where the records the
    file updates are ticked to leave as they are, only where that's another end. Not named: a schedule that's over or of no medication here."""
    from . import records
    lines = med_reminders.listing(db, pid)
    now = records.assemble(db, pid) if lines else None
    if not now:
        return []
    data = crypto.mended(data)
    got = export.check_parts(data)
    rows, today = _to_be(db, pid, got["edits"]), clock.today()
    export.rekey(db, pid, data, got, rows)
    mine = [r for r in medications.listing(db, pid) if not r["own"]]
    has = {r["key"] for r in mine}
    sent = {b["key"]: {**b, "id": None} for _, b in reversed(got["medEntries"]) if not b.get("own") and b["key"] not in has}   # (the first of a key: export.restore)
    # the file's medication records that aren't here, under an import of their own and ids after any here, as they'd be saved
    top = db.execute("SELECT IFNULL(MAX(id), 0) FROM events").fetchone()[0]
    here, details = (dups or {}).get("events") or (), data.get("details") or {}
    more = [({**e, "id": top + n, "imp": -1}, details.get(str(e["id"]))) for n, e in enumerate(data.get("events") or [], 1)
            if isinstance(e, dict) and e.get("k") in medications.MED_KINDS and str(e.get("id")) not in here]
    updated = {i: (body, d) for x in (((dups or {}).get("changed") or {}).get("rows") or {}).values() for i, body, d, *_ in x}
    if not (more or updated or sent or got["edits"]):
        return []
    raw = records.assemble(db, pid, raw=True) or {}

    def with_changes(meds, entries):
        return {m["key"]: m for m in medications.with_entries(meds, [{**r, "hidden": False} for r in entries])[0]}

    def other(m, then):   # the medication m's newest record is in then (as medications.follow finds it), where that's another
        newest = medications._newest(m)
        return next((x for x in then.values() if newest is not None and x["key"] != m["key"] and newest in _ids(x)), None)
    before, hidden = with_changes(medications.history(now), mine), {r["key"] for r in mine if r.get("hidden")}
    lines = [r for r in lines if r["med"] in before and r.get("from")]   # (one with no first day gives nothing)
    entries, goes = [*mine, *sent.values()], {}
    left = with_changes(list(_laid_out(db, pid, raw, rows, {}, more).values()), entries)
    ways = [(left, entries, goes)]
    if updated:   # a medication its source renames takes what's kept by its key along (preview.change, medications.follow)
        laid = _laid_out(db, pid, raw, rows, updated, more)
        goes = {k: x["key"] for k, m in left.items() if (x := other(m, laid))}
        moved = {r["id"]: k for r, _, _, k in medications._plan([({"id": n}, r) for n, r in enumerate(entries)], "key",
                                                               {n: goes[r["key"]] for n, r in enumerate(entries) if r["key"] in goes})}
        after = [{**r, "key": moved.get(n, r["key"])} for n, r in enumerate(entries)]
        ways.insert(0, (with_changes(list(laid.values()), after), after, goes))
    out, left_out = {}, []
    for n, (then, kept, to) in enumerate(ways):
        away = {r["key"] for r in kept if r.get("hidden")}
        for key in dict.fromkeys(r["med"] for r in lines):
            at = to.get(key, key)
            m, its = then.get(at) if key in hidden or at not in away else None, [r for r in lines if r["med"] == key]
            rings = [r for r in its if r["on"] and not r["paused"] and not r["asneeded"] and r["times"] and key not in hidden]
            end = _ending(rings, before[key], m, today)
            reminds = end is not None
            end = end if reminds else _ending(its, before[key], m, today)
            if end is None:
                continue
            if not end and at == key and (x := other(before[key], then)):
                end = {"to": _said(x["name"])}
            x = {"title": _said(before[key]["name"]), "reminds": reminds, **end}
            if not n:
                out[key] = x
            elif out.get(key) != x:   # (another end than the save's as it stands, or none there)
                left_out.append({**x, "left": True})
    return [*out.values(), *left_out]


def _units(db, pid, data, got, now):
    """The unit choices that name or join a chart of the profile's: its labs and the file's named with them, as they'll be."""
    sent, new = got["units"], {}
    kept = unitchoices.chosen(db, pid) if sent else {}
    for _, (test, unit, code, choice, to) in sent:
        look_up = unitchoices.lookup(test, code, unit)
        if look_up not in kept:
            new.setdefault(look_up, {"choice": choice, "to_unit": to})
    if not new:
        return []
    mine = [{**s} for s in now.get("labs") or [] if isinstance(s, dict)]
    labs = mine + [{**s} for s in data.get("labs") or [] if isinstance(s, dict)]
    under = {x[:3]: x[3] for x in got["refiled"]}   # (one the file charts under another test: that test's)
    for s in labs if under else ():
        if isinstance(test := units.test_of(s), str) and (to := under.get(labmap.ident({**s, "name": test}))):
            s.pop(units.ASKED, None)
            s["name"] = to
    tests, asked = {units.test_of(s) for s in mine if not s.get("watch")}, {}

    def choice_of(test, code, unit):
        look_up = unitchoices.lookup(test, code, unit)
        if look_up in new and test in tests:
            asked[look_up] = (test, unit)
        return kept.get(look_up) or new.get(look_up)
    units.name_apart({"labs": labs}, choice_of)
    told = {}   # (test, unit's form) -> the choice it's charted by now
    for s in labs:
        if s.get(units.ALIAS):
            told[(s["name"], units.common.unit_key(s["unit"]))] = ("alias", s[units.ALIAS])
        elif isinstance(a := s.get(units.ASKED), dict) and a.get("chosen"):
            told[(a["test"], units.common.unit_key(s["unit"]))] = (a["chosen"], a["to"])
    out = []
    for test, unit in asked.values():
        if (said := told.get((test, units.common.unit_key(unit)))):
            out.append({"do": f"unit_{said[0]}", "title": _said(test), "unit": _said(unit), "to": _said(said[1])})
    return out


def _edits(db, pid, data, sent, here, raw, now, shown):
    if not sent:
        return []
    file, out, seen = _Events({**data, "events": [kinds.unnoted("event", e) for e in data.get("events") or []]}), [], set()
    mine = _points(raw.get("labs")) if any(x[1][0] == "result_day" for x in sent) else {}
    kept = export.edits_here(db, pid)   # the profile has one of the same kind already, left as it is

    # each kind and title of the entries shown, by source, grouped once for the file's rules; and what the entries moved
    # with a rule (by its batch) are now, so those count with it
    alone = {i for x in now.get("edits") or [] if x["action"] == "kind" for i in x["ids"]}   # moved on their own: a rule leaves them
    rules = {(value.get("batch"), value["k"], value.get("from"), _title(value.get("title"))) for _, (action, key, other, value, _) in sent
             if action == edits.RULE and isinstance(value.get("batch"), str) and not kept(action, key, other, value)}
    is_now, groups, batches, totals = {}, collections.defaultdict(set), collections.defaultdict(set), {}
    if any(x[1][0] == edits.RULE for x in sent):
        sources = {i: edits.source_of(x) for i, x in (now.get("imports") or {}).items()}
        is_now = {i: (e.get("k"), _title(e.get("title"))) for i, e in shown.items()}
        for i, e in shown.items():
            if i not in alone:
                groups[(*is_now[i], sources.get(str(e.get("imp"))))].add(i)

    def with_rule(value, e):   # the rule of the file's that moved e with it, or None
        batch = value.get("batch")
        of = (batch, value["k"], *is_now.get(e["id"], ())) if isinstance(batch, str) else None
        return of if of in rules else None
    if rules:
        for _, (action, key, _, value, _) in sent:
            if action == "kind" and isinstance(value.get("batch"), str) and not kept(action, key, None, value):
                for e in here.found(key, edits._held(value)):
                    if e["id"] in shown and (of := with_rule(value, e)):
                        batches[of].add(e["id"])

    def add(do, e, to=None):
        out.append({"do": do, "title": _said(e.get("title")), "t": _time(e.get("t")), "to": to})

    for _, (action, key, other, value, moved) in sent:
        held = edits._held(value)
        once = (action, key, other, None if held is None else frozenset(held))
        if once in seen or kept(action, key, other, value):
            continue
        seen.add(once)
        if action == edits.RULE:
            title = _title(value.get("title"))
            a = (value.get("from"), title, value.get("source"))
            b = (value.get("batch") if isinstance(value.get("batch"), str) else None, value["k"], value.get("from"), title)
            if (a, b) not in totals:
                totals[(a, b)] = 0 if value["k"] == value.get("from") else len(groups.get(a, ())) + len(batches.get(b, set()) - groups.get(a, set()))
            # an entry of the file's it moved is moved by its key, whatever record here has it (export.restore)
            more = {e["id"] for k in moved if k in file.by_key and not kept("kind", k, None, {}) for e in here.found(k, None)
                    if e["id"] in shown and shown[e["id"]].get("k") in edits.MOVABLE and shown[e["id"]]["k"] != value["k"]}
            if n := totals[(a, b)] + len(more - groups.get(a, set()) - batches.get(b, set())):
                out.append({"do": action, "title": _said(value.get("title")), "to": value["k"], "n": n})
            continue
        if action == "result_day":
            if key in mine:
                name, t = mine[key]
                try:
                    to = edits.shifted(str(t), *edits.result_shift(value))
                except (ValueError, OverflowError):   # no such day: it changes nothing (edits.apply)
                    continue
                out.append({"do": action, "title": _said(name), "t": _time(t), "to": _time(to)})
            continue
        hits = [e for e in here.found(key, held) if e["id"] in shown]
        if action == "merge":
            others = [e for e in here.found(other, edits._held(value, "other_holds")) if e["id"] in shown]
            # one of the two may be the file's alone: the other, the profile's own, changes all the same
            a = hits[0] if hits else next(iter(file.found(key, held)), None)
            b = others[0] if others else next(iter(file.found(other, edits._held(value, "other_holds"))), None)
            if (hits or others) and a is not None and b is not None and a is not b and edits.mergeable(a.get("k"), b.get("k")):
                add(action, shown[b["id"]] if others else b, _said((shown[a["id"]] if hits else a).get("title")))
            continue
        hits, to = [shown[e["id"]] for e in hits], None
        if action == "kind":
            hits, to = [e for e in hits if e.get("k") in edits.MOVABLE and e["k"] != value["k"] and not with_rule(value, e)], value["k"]
        elif action == "not_stay":
            hits = [e for e in hits if e.get("k") == "stay"]
            to = _said(value.get("title")) if hits and value.get("title") and value["title"] != hits[0].get("title") else None
        elif action == "rename":
            hits, to = [e for e in hits if e.get("title") != value["title"]], _said(value["title"])
        elif action == "date":
            hits, to = [e for e in hits if e.get("t") != value["t"]], _time(value["t"])
        if hits:
            add(action, hits[0], to)
    return out


def _same(db, pid, data, sent, raw):
    sent = [x for _, x in sent if x[2]]
    if not sent:
        return []
    mine, theirs = _points(raw.get("labs")), _points(data.get("labs"))
    have = {r[0] for r in db.execute("SELECT pair FROM same_results WHERE profile_id=?", (pid,))}
    out = []
    for a, b, _, _ in sent:
        own = [k for k in (a, b) if k in mine]
        if own and all(k in mine or k in theirs for k in (a, b)) and (pair := crossmatch.pair_hash(a, b)) not in have:
            have.add(pair)
            name, t = mine[own[-1]]
            out.append({"do": "same", "title": _said(name), "t": _time(t)})
    return out


def _refiled(db, pid, sent):
    if not sent:
        return []
    kept = labmap.refiled_as(db, pid)
    mine = {labmap.ident(b) for sid, _, _, b in labmap._series(db, pid) if sid not in kept}
    return [{"do": "refiled", "title": _said(x[1]), "to": _said(to)} for x, to in {x[:3]: x[3] for x in sent}.items() if x in mine and to != x[1]]


def _marks(db, pid, sent, here, raw, shown):
    if not sent:
        return []
    have = {r[0] for r in db.execute("SELECT target FROM cost_marks WHERE profile_id=?", (pid,))}
    mine, out = _payments(raw), []
    events = {k: e for e in shown.values() for k in edits.marked_keys(e)}
    events.update({edits.key_of(e): shown[e["id"]] for es in here.by_key.values() for e in es if e["id"] in shown})
    for _, (key, _) in sent:
        th, p = oop.target_hash(key), mine.get(key)
        if th in have:
            continue
        have.add(th)
        if p is not None:
            out.append({"do": "mark", "title": _said(p.get("payee") or "a payment"), "t": _time(p.get("d"))})
        elif key in events:
            out.append({"do": "mark", "title": _said(events[key].get("title")), "t": _time(events[key].get("t"))})
    return out
