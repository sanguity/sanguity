"""Fix date of a lab day or a lab event (edits.py's "date" on either): its own results move with it, in Labs as on the
Timeline. edits.apply() has Draws.place() move them before anything is hidden or merged, so hiding or showing one never
changes a date, and Draws.mark() say afterwards which lab day each result is on.

  - Every date counts from the times before any date was fixed (result_day edits applied), never from another fix's.
  - A lab day takes the new time; its lab events and results move by as many days. One at the lab day's own time takes its
    new clock too, any other keeps its own (moved()). A time with a UTC offset is read as the person who fixed the date saw
    it (_wall()), and the new one is written with none, as the time typed is.
  - A lab event with a date of its own is at that. Its lab day's, fixed later, takes it along only if it was on that day.
    One off its lab day's day gets a lab day of its own, made up; once each has a date of its own off it, the lab day goes
    along with the last: none is left empty.
  - Merged into it, a lab day or lab event of the same day with no date of its own fixed moves along (_leads()).
  - A result whose own date was fixed later (a result_day edit) stays where that put it, and that moves no other: the dates
    fixed before count its lab event as on its lab day until then (_settle()).
  - A lab day already on the new day is left as it is: there are two then, and each result there says which it's
    on (edits.ON_DRAW), for the badge of each (util-app.js labDraws, crossmatch._draws).
  - An exact copy, in a lab event hidden before, of a result moved is the one moved, and is left out (_copies()).
"""
import collections, functools, heapq

from . import crossmatch, edits, ranges

NEVER = float("inf")


def _day(t):
    return str(t or "")[:10]


def _wall(t, tz):
    """The time t as a clock in the zone tz (None: the server's) shows it, without an offset; None for one that isn't a time."""
    at = edits._parse(t)
    if at is None or at.tzinfo is None:
        return at
    try:
        return at.astimezone(tz).replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return at.replace(tzinfo=None)


def _same_day(a, b, tz):
    x, y = _wall(a, tz), _wall(b, tz)
    return _day(a) == _day(b) if x is None or y is None else x.date() == y.date()


def moved(t, was, to, tz):
    """The time t of what a lab day or a lab event holds, moved with it from was to to (the docstring's second rule); on
    to's own day where it can't be worked out."""
    s, at, a, b = str(t or ""), _wall(t, tz), _wall(was, tz), _wall(to, tz)
    if at is None or a is None:
        return edits._move_day(s, _day(to))
    try:
        day = (at.date() + (b.date() - a.date())).isoformat()
    except OverflowError:
        day = _day(to)
    if len(s) == 10:
        return day
    return day + "T" + (b if (at.hour, at.minute) == (a.hour, a.minute) else at).strftime("%H:%M:%S")


def _listed(ev, details):
    own = {}
    for i, e in ev.items():
        d = details.get(str(i)) if e["k"] == "lab" else None
        for c in d["ids"] if isinstance(d, dict) and isinstance(d.get("ids"), list) else []:
            if (ev.get(c) or {}).get("k") == "labitem":
                own.setdefault(c, i)
    return own


def imported(events, details, again):
    """({lab day or lab event: its time}, {lab event: the lab day that lists it}, {}, again), before a result_day edit moves
    any; _apply_result_days fills the third: {a lab event it split off: the one its rows were in}. again: {a result_day edit
    made in place of an earlier one: the first's id}."""
    ev = {e["id"]: e for e in events if e.get("k") in edits.LAB_KINDS}
    return {i: e.get("t") for i, e in ev.items()}, _listed(ev, details), {}, again


class Draws:
    def __init__(self, dates, merges, events, details, labs, imported):
        """dates: [(edit's id, the time typed, the time zone it was typed in, [the ids it finds])], oldest first; merges:
        {merged-in lab day or lab event: the one it's in}, whether or not either is hidden; the rest as the records are
        before anything is moved, hidden or merged, but for the result_day edits (rows); imported: imported() from before
        those, or None where there are none."""
        self.labs, self.into = labs, merges
        self.ev = {e["id"]: e for e in events if e.get("k") in edits.LAB_KINDS}
        self.base = {i: e.get("t") for i, e in self.ev.items()}
        self.own = _listed(self.ev, details)   # lab event -> the lab day that lists it
        self.fix, self.hits = {}, {}   # event -> its own fix (edit id, new time, zone), the newest; edit id -> what it finds
        for rid, to, tz, ids in dates:
            if edits._parse(to) is not None:
                self.hits[rid] = ids
                self.fix.update(dict.fromkeys(ids, (rid, to, tz)))
        self._pair(details)
        self.first, self.native, split, again = imported or (self.base, self.own, {}, {})
        marks = collections.defaultdict(list)
        for i, xs in self.points.items():
            marks[split.get(i, i)] += [again.get(rid := self._row_edit(x), rid) for x in xs]
        self.gone = {i: max(ids) if (ids := marks[i]) and all(ids) else NEVER for i in self.native}   # the edit that took the last of its results out by its row
        self._times()

    def _pair(self, details):
        """self.p {point: its time}, its lab events (self.of) and its row's point (self.row); self.bare: {a result
        that no row shows: [its lab day]}. A point is (series index, field, index)."""
        self.p, self.of, self.row, self.bare = {}, {}, {}, {}
        rows = crossmatch._rows({"events": list(self.ev.values()), "details": details})
        days = collections.defaultdict(list)
        for i, e in self.ev.items():
            if e["k"] == "lab":
                days[(e.get("imp"), _day(e.get("t")))].append(i)
        alike_ = collections.defaultdict(list)
        for n, s in enumerate(self.labs):
            if not isinstance(s, dict) or s.get("watch"):
                continue
            for field in ("pts", "txt"):
                for k, p in enumerate(s.get(field) if isinstance(s.get(field), list) else []):
                    if not (isinstance(p, list) and p):
                        continue
                    x = (n, field, k)
                    self.p[x] = p[0]
                    named, alike = crossmatch._rows_of(rows, s, p)
                    at = edits._pick_rows(named or alike, s, p, details, self.ev)
                    if named or len({i for i, _ in at}) == 1:
                        alike_[(n, field, tuple(at))].append(x)
                    elif not at and len(ds := days.get((s.get("imp"), _day(p[0]))) or []) == 1:
                        self.bare[x] = ds
        for (_, _, at), xs in alike_.items():   # as many results as rows: a row each; else one result in several reports
            for j, x in enumerate(xs):
                mine = [at[j]] if len(xs) == len(at) else list(at)
                self.of[x] = [i for i, _ in mine]
                for r in mine:
                    self.row.setdefault(r, x)
        self.points = collections.defaultdict(list)
        for x, of in self.of.items():
            for i in of:
                self.points[i].append(x)

    def _row_edit(self, x):
        """The edit that fixed point x's own date, by its row (0: none)."""
        n, field, k = x
        return ((self.labs[n].get(edits.EDITED_DAY) or {}).get(("" if field == "pts" else "t") + str(k)) or {"id": 0})["id"]

    def _later(self, x, rid):
        """Whether point x has its own date fixed by an edit later than rid."""
        return self._row_edit(x) > rid

    @functools.cached_property
    def _rows_from(self):
        return {i: min(map(self._row_edit, xs)) for i, xs in self.points.items() if xs}

    def _from(self, i):
        """The first edit that fixed the own date of a result of lab event i; 0 where one of them has none, or it has no results."""
        return self._rows_from.get(i, 0)

    def _stays(self, i, rid):
        return self._from(i) > rid

    def _root(self, i):
        while i in self.into:
            i = self.into[i]
        return i

    def _leads(self, x):
        """The lab day or lab event x is merged into and moves along with, or None: one whose date (or lab day's) is fixed,
        x being of the same day, with no date fixed of its own or, unless it's the same, of its own lab day."""
        h, a = self._root(x), self.own.get(x)
        b = self.own.get(h)
        if h == x or x in self.fix or (a in self.fix and a != b) or (a is not None and a == b and h not in self.fix):
            return None
        f = self.fix.get(h) or self.fix.get(b)
        return h if f and not self._stays(h, f[0]) and _same_day(self.base[x], self.base[h], f[2]) else None

    def _times(self):
        """self.t: each lab day's and lab event's new time; self.by: the (edit id, zone) that moved it last; self.along:
        the lab events that moved as their lab day did."""
        self.t, self.by, self.along = dict(self.base), {}, set()
        lead = {x: h for x in self.ev if (h := self._leads(x)) is not None}
        holds, natives, merged = (collections.defaultdict(list) for _ in range(3))
        for i, e in self.ev.items():
            if e["k"] == "labitem" and i not in lead:
                if i in self.own:
                    holds[self._root(self.own[i])].append(i)
                elif i in self.fix:
                    self._set(i, self.fix[i][1], self.fix[i])
        for i, a in self.native.items():
            if a in self.ev and i not in lead:
                natives[self._root(a)].append(i)
        for d in self.into:
            if self.ev[d]["k"] == "lab":
                merged[self._root(d)].append(d)
        days = {d for i in self.fix for d in ([i] if self.ev[i]["k"] == "lab" else [self.own.get(i), self.native.get(i)]) if d in self.ev}
        for a in {self._root(d) for d in days}:
            self._settle(a, holds[a], natives[a], merged[a], lead)
        for x, h in lead.items():
            if self.ev[x]["k"] == "labitem" and h in self.by:
                self._set(x, moved(self.base[x], self.base[h], self.t[h], self.by[h][1]), (self.by[h][0], None, self.by[h][1]))

    def _set(self, i, t, fix):
        self.t[i], self.by[i] = t, (fix[0], fix[2])

    def _settle(self, a, items, natives, merged, lead):
        """The lab day a, with the lab days merged into it: each date fixed, and each lab event emptied by its rows, in the
        order it was done, so nothing done later changes what a fix moved. natives: the lab events imported in them; one
        whose results all left by their rows is there as (its id,) until the last did (self.gone). items: those listed now;
        one a row put there goes along with a lab day fixed later if it's on its day, but holds the lab day only once no
        native is left."""
        went, group = [d for d in merged if lead.get(d) == a], (a, *merged)
        was_in = {i if self.gone[i] == NEVER else (i,): i for i in natives}
        gone = {k: self.gone[i] for k, i in was_in.items()}
        home = {**self.own, **{k: self.native[i] for k, i in was_in.items()}}
        first = {**{i: self.base[i] for i in items}, **{d: (self.first if natives else self.base).get(d, self.base[d]) for d in group},
                 **{k: self.first[i] for k, i in was_in.items()}}
        at, by, off = dict(first), {}, {}   # each one's time as it goes, the fix that moved it last, and its own fix
        steps = [(self.fix[i][0], i) for i in {*group, *items, *natives} if i in self.fix]
        # kept as the steps go, so that none looks at every lab event: there, those a row hasn't taken away yet; put, those a
        # row has put there; bare, those of each with no fix of their own; fixed, those with one, the last fixed first
        there, put = dict.fromkeys(gone), {}
        leaving, coming = sorted(gone, key=gone.get, reverse=True), sorted((x for x in items if x not in gone), key=self._from, reverse=True)
        bare, fixed = (set(gone), set()), ([], [])
        order = {x: n for n, x in enumerate(dict.fromkeys([*gone, *items]))}
        homes, listers = collections.defaultdict(list), {self.own[x] for x in items}
        for x in [*gone, *coming]:
            homes[home[x]].append(x)
        # whether one is on the lab day's day: on, one that is; ask, those not looked at since they or the lab day (seen) changed
        on, ask, seen, as_was = None, [], None, False   # as_was: the group is at its own times
        for rid, i in sorted([*steps, *((r, k) for k, r in gone.items() if r < NEVER)], key=lambda x: x[0]):
            while leaving and gone[leaving[-1]] <= rid:
                there.pop(k := leaving.pop())
                bare[0].discard(k)
            while coming and self._from(coming[-1]) <= rid:
                put[x := coming.pop()] = True
                bare[1].add(x)
                ask.append(x)
            if isinstance(i, tuple):
                if not there:
                    first.update({d: self.base[d] for d in group})
            elif self.ev[i]["k"] == "labitem":
                i = (i,) if (i,) in there else i
                if i not in there and (i not in put or self.gone.get(i, 0) > rid):
                    continue
                f = self.fix[was_in.get(i, i)]
                at[i], by[i], off[i] = f[1], f, f
                self.along.discard(i)
                bare[i in put].discard(i)
                heapq.heappush(fixed[i in put], (-f[0], order[i], i))
                ask.append(i)
                on = None if on == i else on
            else:
                _, to, tz = f = self.fix[i]
                days, was = [a, *went] if i == a else [i], at[i]
                held, those = set(days), [x for x in ([*there, *put] if i == a else homes[i]) if x in there or x in put]
                near = {x for x in those if (x in put or x in off) and _same_day(at[x], was, tz)}
                mine = {x for x in those if x in there and home[x] in held and x not in off}
                if not mine and not near and not listers.isdisjoint(held):
                    continue   # (what it moved was all put elsewhere since)
                for x in near:
                    at[x], by[x] = moved(at[x], was, to, tz), f
                for x in mine:
                    at[x], by[x] = moved(first[x], first[i], to, tz), f
                    self.along.add(x)
                for d in days:
                    at[d], by[d] = to if d == i else moved(first[d], first[i], to, tz), f
                ask += [*near, *mine]
                on, as_was = None if on in near or on in mine else on, False
                continue
            here, zone = there or put, (by.get(a) or (0, 0, None))[2]
            if seen != (now := (bool(there), at[a], zone)):
                on, ask, seen = None, list(here), now
            on = on if on in here else None
            while on is None and ask:
                x = ask.pop()
                if x in here and _same_day(at[x], at[a], off[x][2] if x in off else zone):
                    on = x
            if on is not None:
                continue
            if here and not bare[not there]:   # the last takes its lab day along
                last = fixed[not there]
                while last[0][2] not in here:
                    heapq.heappop(last)
                x = last[0][2]
                tz = off[x][2]
                at[a], by[a] = moved(first[a], first[x], at[x], tz) if _same_day(first[a], first[x], tz) else at[x], off[x]
                as_was = False
            elif not there and not as_was:   # what it lists now was put on its own day
                for d in group:
                    at[d] = self.base[d]
                    by.pop(d, None)
                as_was = True
        for i in {*group, *items} & set(by):
            self._set(i, at[i], by[i])

    def place(self, details):
        """The lab days and lab events at their new times, each listed by its lab day or one made up. -> (the made-up lab
        days, the ids of the lab days changed, {edit id: the ids it changed})."""
        changed, made, used = {self.own.get(i, i) for i in self.by}, {}, set(self.ev)
        nid, away = edits.SYNTH_BASE + 2 * max(self.hits, default=0), collections.defaultdict(set)   # away: {lab day: those off it}
        self.left = {}   # a lab event off its lab day's day -> the edit that took one from the other
        for i, a in self.own.items():
            zone = (self.by.get(i) or self.by.get(a) or (0, None))[1]
            if i in self.along or i not in self.by and a not in self.by or any(_same_day(self.t[i], self.t[d], zone) for d in (a, self._root(a))):
                continue
            self.left[i] = max(self.by[x][0] for x in (i, a) if x in self.by)
            at = _wall(self.t[i], zone)
            key = (self.ev[i].get("imp"), str(at.date()) if at else _day(self.t[i]))
            if key not in made:
                while nid in used:
                    nid += 2
                used.add(nid)
                self.t[nid] = self.t[i]
                made[key] = {"id": nid, "k": "lab", "imp": key[0], "t": self.t[i], "title": edits.common.lab_day_title(0), "sub": "",
                             "synthetic": True, edits.IDENT: [f"result_day_day:{nid}"]}
                details[str(nid)] = {"type": "labday", "ids": []}
            to = made[key]["id"]
            details[str(to)]["ids"].append(i)
            away[a].add(i)
            changed.add(to)
        for a, gone in away.items():
            details[str(a)] = {**details[str(a)], "ids": [c for c in details[str(a)]["ids"] if c not in gone]}
        for i, e in self.ev.items():
            if self.t[i] != self.base[i]:
                e["t"] = self.t[i]
        self._results(details)
        with_it = collections.defaultdict(list)
        for i, (r, _) in self.by.items():
            with_it[r].append(i)
        applied = {rid: list(dict.fromkeys([*ids, *with_it[rid]])) for rid, ids in self.hits.items()}
        return list(made.values()), {str(i) for i in changed}, applied

    def hidden_with(self, a, hid, only):
        """The lab events that left the lab day a and are hidden with it, by the edit hid: those that left later, or all of
        them where it isn't said to hide only those on it then (one made before their dates moved their results)."""
        return [i for i, rid in self.left.items() if self.own[i] == a and not (only and rid < hid)]

    def _results(self, details):
        """self.moved: {point: the edit that moved it}, its new time in self.p; and in a lab event's details, where each
        row is found (edits.ROWS_FROM) if its result isn't on the lab event's day."""
        self.moved = {}
        for x in self.p:
            by = [i for i in self.of.get(x) or self.bare.get(x) or () if i in self.by]
            if by:
                i = max(by, key=lambda i: self.by[i][0])
                rid, zone = self.by[i]
                if not self._later(x, rid):
                    self.p[x], self.moved[x] = moved(self.p[x], self.base[i], self.t[i], zone), rid
        for i, e in self.ev.items():
            d = details.get(str(i))
            if e["k"] != "labitem" or not isinstance(d, dict) or not isinstance(d.get("rows"), list):
                continue
            at = [[e.get("imp"), self.p[x]] if (x := self.row.get((i, j))) is not None and _day(self.p[x]) != _day(self.t[i]) else None
                  for j in range(len(d["rows"]))]
            if any(at):
                details[str(i)] = {**d, edits.ROWS_FROM: at}
                e[edits.FOLDED] = [*(e.get(edits.FOLDED) or []), *{_day(x[1]): x for x in at if x}.values()]

    def mark(self, details, into, hides, apart, linked):
        """Once what's hidden and merged is settled (details: the records', without those; into: {each one merged in: the one
        it's in}): the results' new times in their series, and the lab day each is on where there are two that day. hides:
        {lab event hidden: the edit's id}; apart, linked: crossmatch.not_same's pairs and crossmatch.linked's results."""
        up = {i: int(k) for k, d in details.items() if isinstance(d, dict) and d.get("type") == "labday" for i in d.get("ids") or []}
        on = {}   # point -> its lab day; 0: all its reports hidden (crossmatch.unlisted)
        for x in self.p:
            of = [into.get(i, i) for i in self.of.get(x) or self.bare.get(x) or ()]
            shown = [i for i in of if str(i) in details]
            on[x] = (next((up.get(i) for i in shown), 0 if of else None) if x in self.of else shown[0] if shown else None)
        out = self._copies(on, hides, apart, linked)
        touched = {on[x] for x in self.moved} - {0, None}
        days = {_day(self.p[x]) for x, d in on.items() if d in touched}
        there = collections.defaultdict(set)   # each day's lab days: one's results are its own without a mark
        for t, d in [*((self.t.get(d), d) for d in on.values()), *((self.p[x], d) for x, d in on.items())]:
            there[_day(t)].add(d or None)
        on = {x: d for x, d in on.items() if d is not None and _day(self.p[x]) in days and (d == 0 or len(there[_day(self.p[x])] - {None}) > 1)}
        for n, field in {x[:2] for x in [*self.moved, *on, *out]}:
            s, pre = self.labs[n], "" if field == "pts" else "t"
            marks = s.get(edits.EDITED_DAY) if isinstance(s.get(edits.EDITED_DAY), dict) else {}
            got = []
            for k, p in enumerate(s[field]):
                m, x = marks.get(pre + str(k)), (n, field, k)
                if x in out:
                    continue
                if x in self.moved:
                    first = m["t"] if m else str(p[0])
                    m, p = {"id": self.moved[x], "was": _day(first), "t": first}, [self.p[x], *p[1:]]
                got.append((p, m, on.get(x)))
            got.sort(key=lambda y: str(y[0][0]) if isinstance(y[0], list) and y[0] else "")
            if field == "pts" and len(got) < len(s[field]):
                s["n"] = len(got)
            s[field] = [y[0] for y in got]
            for name, c in ((edits.EDITED_DAY, 1), (edits.ON_DRAW, 2)):
                if new := {**{k: m for k, m in (s.get(name) or {}).items() if k.startswith("t") != bool(pre)},
                           **{pre + str(k): y[c] for k, y in enumerate(got) if y[c] not in (None, {})}}:
                    s[name] = new
                else:
                    s.pop(name, None)
        if out:
            gone = {n for n, _, _ in out if not self.labs[n].get("pts") and not self.labs[n].get("txt")}
            self.labs[:] = [s for n, s in enumerate(self.labs) if n not in gone]

    def _copies(self, on, hides, apart, linked):
        """The results, in lab events hidden before a date was fixed, that are exact copies (as crossmatch.copies has
        them) of one it moved from another source, and of none left there: one result, shown on the day fixed."""
        by = collections.defaultdict(lambda: ([], []))
        for x in self.of:
            n, field, k = x
            s = self.labs[n]
            p = [*s[field][k], *[None] * 6]
            said = (crossmatch._num(p[1]), str(p[5] or "").strip()) if field == "pts" else " ".join(str(p[1] or "").split())
            by[(field, s.get("name"), s.get("unit") or "", str(p[0]), said)][on[x] == 0].append(x)
        out = set()
        for seen, off in by.values():
            for x in off:
                n, field, k = x
                hid = min((hides[i] for i in self.of[x] if i in hides), default=None)
                if x in self.moved or hid is None or field == "pts" and linked & {
                        key := crossmatch.result_key(self.labs[n], k), crossmatch.with_imp(key, self.labs[n].get("imp"))}:
                    continue
                one = [y for y in seen if self.labs[y[0]].get("imp") != self.labs[n].get("imp") and self._one(x, y, apart)]
                if one and all(self.moved.get(y, 0) > hid for y in one):
                    out.add(x)
        return out

    def _one(self, x, y, apart):
        (sa, a), (sb, b) = ((self.labs[n], (n, field, k)) for n, field, k in (x, y))
        if x[1] == "pts" and not ranges.agree(*(crossmatch.said(self.labs[n]["pts"][k]) for n, _, k in (x, y))):
            return False
        return not apart or crossmatch.pair_hash(*crossmatch.keys_for(
            crossmatch.result_key(sa, a[2], a[1]), sa.get("imp"), crossmatch.result_key(sb, b[2], b[1]), sb.get("imp"))) not in apart
