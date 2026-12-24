"""Which of the corrections an uploaded Sanguity export brings change records the profile has, for the import's review to
name before it's saved (jobs._report's "corrects"); the export's changes to medications and their supply settings too.

Each is found as it would be once saved: an edit by the key of its record (edits.keys_of, and what a lab event held, #937),
a fixed date and a same-result link by the result's point key, a re-filed lab by its key, name and unit, a unit choice by
its test and unit, a Costs mark by its payment's or claim's key, a medication's change by its grouping key, as the
records will have it then (_meds). Whether the file holds the record too makes no difference. Not named: one the profile
already has a correction of the same kind for (export.restore leaves that as it is), one of a record that isn't shown now
(hidden, or merged into another), or one that says what the record says already. A category rule counts once, however many
entries it moves.
"""
import collections, json

from . import bidi, crypto, crossmatch, edits, export, kinds, labmap, med_supply, medications, oop, unitchoices, units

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


def _laid_out(db, pid, raw, rows, updated):
    """The records' medications by key (medications.history) with the edits in rows, and the records in updated ({id: (its
    body, details)}) as they'd be."""
    kept = [e for e in raw.get("events") or [] if isinstance(e, dict) and e.get("k") not in edits.LAB_KINDS]
    data = {"events": [{**(updated[e["id"]][0] if e["id"] in updated else e), "id": e["id"], "imp": e.get("imp")} for e in kept],
            "details": {i: d for e in kept if (i := str(e["id"])) and (
                d := updated[e["id"]][1] if e["id"] in updated else (raw.get("details") or {}).get(i)) is not None}}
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
    have = collections.defaultdict(list)   # the profile's own, as export.restore compares them
    for r in db.execute("SELECT target, action, other, value FROM edits WHERE profile_id=?", (pid,)):
        have[(r["target"], r["action"], r["other"])].append(edits._held(edits._dec(r["value"])))

    def kept(action, key, other, value):   # the profile has one of the same kind already, left as it is
        held = edits._held(value)
        return any(not held or not h or held & h for h in have.get((edits.target_hash(key), action, edits.target_hash(other) if other else None), ()))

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
