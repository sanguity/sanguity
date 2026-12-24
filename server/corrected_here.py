"""Which of the corrections an uploaded Sanguity export brings change records the profile has and the file hasn't, for the
import's review to name before it's saved (jobs._report's "corrects").

Each is found as it would be once saved: an edit by the key of its record (edits.keys_of, and what a lab event held, #937),
a fixed date and a same-result link by the result's point key, a re-filed lab by its key, name and unit, a Costs mark by its
payment's or claim's key. One on a record the file holds too isn't named (the file says what that record is), nor one the
profile already has a correction of the same kind for (export.restore leaves that as it is), nor one of a record that isn't
shown now (hidden, or merged into another). A category rule counts once, however many entries it moves.
"""
import collections

from . import bidi, crypto, crossmatch, edits, labmap, oop

NAMED = 5            # as many as the review names; the rest are counted
TITLE_MAX = 120      # of a title in the review's line
# what takes most away first, so a long file's few that hide or merge records are among those named
ORDER = ("hide", "merge", "same", "date", "result_day", edits.RULE, "kind", "not_stay", "rename", "refiled", "mark")


def _said(title):
    """A title for the review's line: on one line, no direction controls (it's put in a sentence), not too long."""
    text = " ".join(bidi.strip(str(title or "")).split())
    return text[:TITLE_MAX - 1] + "…" if len(text) > TITLE_MAX else text


def _time(t):
    """A record's or correction's time, whole: the page says its day in the person's zone."""
    return str(t)[:40] if t else None


def _same_title(e, title):
    """As a category rule finds its entries (edits.apply)."""
    return str(e.get("title") or "").strip().casefold() == str(title or "").strip().casefold()


class _Events:
    """The events of a set of records, by the keys an edit finds them by."""
    def __init__(self, data):
        self.details = data.get("details") if isinstance(data.get("details"), dict) else {}
        self.all = [e for e in data.get("events") or [] if isinstance(e, dict)]
        self.by_key, self.own = collections.defaultdict(list), collections.defaultdict(list)
        for e in self.all:
            self.own[edits.key_of(e)].append(e)
            for k in edits.keys_of(e):
                self.by_key[k].append(e)

    def held(self, e):
        return edits.holds(e.get("k"), self.details.get(str(e.get("id"))), lambda i: self.details.get(str(i)))

    def found(self, key, held):
        return [e for e in self.by_key.get(key, ()) if held is None or held & self.held(e)]

    def has(self, e, held):
        """Whether one of these is e, another set's, which held held: its key, and for a lab event something of the same."""
        return any(not held or not (mine := self.held(x)) or held & mine for x in self.own.get(edits.key_of(e), ()))


def _points(labs):
    """{point key: (the series' name, its time)} of the results in labs."""
    return {crossmatch.point_key(s, p): (s.get("name"), p[0]) for s in labs or [] if isinstance(s, dict)
            for field in ("pts", "txt") for p in s.get(field) or [] if isinstance(p, list) and p}


def _payments(data):
    pays = data["outOfPocket"].get("payments") if isinstance(data.get("outOfPocket"), dict) else None
    return {oop.payment_key(p): p for p in pays or [] if isinstance(p, dict)}


def found(db, pid, data):
    """{"n": how many, "items": the first NAMED} of data's (an export's data.json, checked) corrections that change records
    of profile pid that aren't in it, or None. An item: {"do": one of ORDER, "title", "t": its record's day, and "to": what
    it becomes (a title, a day, a category, another record's title), "n": how many entries a rule moves}."""
    from . import export, records
    data = crypto.mended(data)
    got = export.check_parts(data)
    if not any(got[k] for k in ("edits", "same", "marks", "refiled")):
        return None
    raw = records.assemble(db, pid, raw=True)
    if not raw:
        return None
    now = records.assemble(db, pid)
    shown = {e["id"]: e for e in now.get("events") or [] if isinstance(e, dict) and "id" in e}
    out = [*_edits(db, pid, data, got["edits"], raw, now, shown), *_same(db, pid, data, got["same"], raw),
           *_refiled(db, pid, data, got["refiled"]), *_marks(db, pid, data, got["marks"], raw, shown)]
    if not out:
        return None
    out.sort(key=lambda x: ORDER.index(x["do"]))
    return {"n": len(out), "items": [{k: v for k, v in x.items() if v is not None} for x in out[:NAMED]]}


def _edits(db, pid, data, sent, raw, now, shown):
    here, file, out, seen = _Events(raw), _Events(data), [], set()
    mine, theirs = _points(raw.get("labs")), _points(data.get("labs"))
    have = collections.defaultdict(list)   # the profile's own, as export.restore compares them
    for r in db.execute("SELECT target, action, other, value FROM edits WHERE profile_id=?", (pid,)):
        have[(r["target"], r["action"], r["other"])].append(edits._held(edits._dec(r["value"])))

    def kept(action, key, other, value):   # the profile has one of the same kind already, left as it is
        held = edits._held(value)
        return any(not held or not h or held & h for h in have.get((edits.target_hash(key), action, edits.target_hash(other) if other else None), ()))

    # the file's rules by their batch: an entry one moved is the rule's, not a correction of its own
    rules = {value["batch"]: value for _, (action, key, other, value, _) in sent
             if action == edits.RULE and isinstance(value.get("batch"), str) and not kept(action, key, other, value)}
    sources = {i: edits.source_of(x) for i, x in (now.get("imports") or {}).items()}
    alone = {i for x in now.get("edits") or [] if x["action"] == "kind" for i in x["ids"]}   # moved on their own: a rule leaves them

    def add(do, e, to=None, n=None):
        out.append({"do": do, "title": _said(e.get("title")), "t": _time(e.get("t")), "to": to, "n": n})

    for _, (action, key, other, value, _) in sent:
        held = edits._held(value)
        once = (action, key, other, None if held is None else frozenset(held))
        if once in seen or kept(action, key, other, value):
            continue
        seen.add(once)
        if action == edits.RULE:
            title = value.get("title")
            hits = [e for e in shown.values() if e.get("k") == value.get("from") and _same_title(e, title) and not file.has(e, None)]
            moved = [e for e in hits if e["id"] not in alone and sources.get(str(e.get("imp"))) == value.get("source")]
            by_hand = {e["id"] for _, (a, k, _, v, _) in sent
                       if a == "kind" and v["k"] == value["k"] and v.get("batch") and v["batch"] == value.get("batch")
                       for e in here.found(k, edits._held(v))}
            moved += [e for e in hits if e["id"] in by_hand and e not in moved]
            if moved and value["k"] != value.get("from"):
                out.append({"do": action, "title": _said(value.get("title")), "t": None, "to": value["k"], "n": len(moved)})
            continue
        if action == "result_day":
            if key in mine and key not in theirs:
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
            # one of the two may be the file's: the other, the profile's own, changes all the same
            a = hits[0] if hits else next(iter(file.found(key, held)), None)
            b = others[0] if others else next(iter(file.found(other, edits._held(value, "other_holds"))), None)
            if a is None or b is None or a is b or not edits.mergeable(a.get("k"), b.get("k")):
                continue
            if any(x and not file.has(x[0], here.held(x[0])) for x in (hits, others)):
                add(action, shown.get(b["id"], b) if others else b, _said((shown.get(a["id"], a) if hits else a).get("title")))
            continue
        hits = [shown[e["id"]] for e in hits if not file.has(e, here.held(e))]
        if action == "kind":
            rule = rules.get(value.get("batch")) if isinstance(value.get("batch"), str) else None
            hits = [e for e in hits if e.get("k") in edits.MOVABLE and e["k"] != value["k"] and not (
                rule and rule["k"] == value["k"] and e["k"] == rule.get("from")
                and _same_title(e, rule.get("title")))]
        elif action == "not_stay":
            hits = [e for e in hits if e.get("k") == "stay"]
        if hits:
            add(action, hits[0], {"rename": lambda: _said(value.get("title")), "date": lambda: _time(value.get("t")),
                                  "kind": lambda: value["k"]}.get(action, lambda: None)())
    return out


def _same(db, pid, data, sent, raw):
    sent = [x for _, x in sent if x[2]]
    if not sent:
        return []
    mine, theirs = _points(raw.get("labs")), _points(data.get("labs"))
    have = {r[0] for r in db.execute("SELECT pair FROM same_results WHERE profile_id=?", (pid,))}
    out = []
    for a, b, _, _ in sent:
        own = [k for k in (a, b) if k in mine and k not in theirs]
        if own and all(k in mine or k in theirs for k in (a, b)) and (pair := crossmatch.pair_hash(a, b)) not in have:
            have.add(pair)
            name, t = mine[own[-1]]
            out.append({"do": "same", "title": _said(name), "t": _time(t)})
    return out


def _refiled(db, pid, data, sent):
    if not sent:
        return []
    ident = lambda s: (s["key"] if isinstance(s.get("key"), str) else None, s.get("name"), str(s.get("unit") or ""))   # noqa: E731
    theirs = {ident(s) for s in data.get("labs") or [] if isinstance(s, dict)}
    kept, series = labmap.refiled_as(db, pid), labmap._series(db, pid)
    mine = {ident(b) for sid, _, _, b in series if sid not in kept}
    return [{"do": "refiled", "title": _said(name), "to": _said(to)} for (key, name, unit), to in {x[:3]: x[3] for x in sent}.items()
            if (key, name, unit) in mine and (key, name, unit) not in theirs and to != name]


def _marks(db, pid, data, sent, raw, shown):
    if not sent:
        return []
    have = {r[0] for r in db.execute("SELECT target FROM cost_marks WHERE profile_id=?", (pid,))}
    mine, theirs, file, out = _payments(raw), _payments(data), _Events(data), []
    events = {k: e for e in shown.values() for k in edits.marked_keys(e)}
    events.update({edits.key_of(e): shown[e["id"]] for e in _Events(raw).all if e["id"] in shown})
    for _, (key, _) in sent:
        th, p = oop.target_hash(key), mine.get(key)
        if th in have:
            continue
        have.add(th)
        if p is not None and key not in theirs:
            out.append({"do": "mark", "title": _said(p.get("payee") or "a payment"), "t": _time(p.get("d"))})
        elif p is None and key in events and key not in file.by_key:
            out.append({"do": "mark", "title": _said(events[key].get("title")), "t": _time(events[key].get("t"))})
    return out
