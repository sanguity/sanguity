"""Fix date of a lab day or a lab event (edits.py's "date" on either): its own results move with it, in Labs as on the
Timeline. edits.apply() calls Draws once the result_day edits are applied, notes what its merges join, and has it move
the dates last, when what's hidden and merged is settled as it would be with no date fixed.

  - The event takes the new time; its results and, for a lab day, its lab events move by as many days. One at the event's
    own time takes its new clock too, any other keeps its own; where both times have a UTC offset, it stays as far from
    the event as it was (moved()): the new time is as typed, with no offset, so each reads right beside it for any viewer.
  - Nothing else moves, but: a lab day (or lab event) merged into it that was on the same day as imported and has no date
    of its own fixed; and a hidden lab event's result that is an exact copy of one shown, which stays with that one.
  - A result whose own date was fixed later (a result_day edit) stays where that put it.
  - A lab day already on the new day is left as it is: there are two then, and each result there says which it's
    on (edits.ON_DRAW), for the badge of each (util-app.js labDraws, crossmatch._draws). A lab event moved off its lab day's
    day, others left there, gets a lab day of its own, made up; the last one takes the lab day along.
"""
import collections

from . import crossmatch, edits, ranges


def _day(t):
    return str(t or "")[:10]


def moved(t, was, to):
    """The time t of what a lab day or a lab event holds, moved with it from was to to (the docstring's first rule).
    OverflowError where there's no such day."""
    s, at, a, b = str(t or ""), edits._parse(t), edits._parse(was), edits._parse(to)
    if at is None or a is None:
        return edits._move_day(s, _day(to))
    if at.tzinfo and a.tzinfo:
        return (b.replace(tzinfo=None) + (at - a)).isoformat(timespec="seconds")
    day = (at.date() + (b.date() - a.date())).isoformat()
    if len(s) == 10:
        return day
    return day + "T" + (b if (at.hour, at.minute) == (a.hour, a.minute) else at).strftime("%H:%M:%S")


class Draws:
    def __init__(self, dates, imported, events, details, labs):
        """dates: [(edit's row, its value, [the lab days or lab events it finds])], oldest first; imported: {id: each
        one's time as imported}; the rest as the records are before anything is hidden or merged."""
        self.dates, self.imported, self.labs = dates, imported, labs
        self.ev = {e["id"]: e for e in events if e.get("k") in edits.LAB_KINDS}
        self.t = {i: e.get("t") for i, e in self.ev.items()}
        self.own = {}      # lab event -> the lab day that lists it
        for i, e in self.ev.items():
            for c in (details.get(str(i)) or {}).get("ids") or [] if e["k"] == "lab" else []:
                if (self.ev.get(c) or {}).get("k") == "labitem":
                    self.own.setdefault(c, i)
        self.rows = {}     # a lab event others are merged into -> the (lab event, row) each of its rows is
        self.joined = {}   # and those lab events
        self._pair(details)

    def _pair(self, details):
        """self.p {point: its time}, its lab events (self.of) and its row's point (self.row); self.bare: a lab day's
        results that no row shows. A point is (series index, field, index)."""
        self.p, self.of, self.row, self.bare = {}, {}, {}, collections.defaultdict(list)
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
                        self.bare[ds[0]].append(x)
        for (_, _, at), xs in alike_.items():   # as many results as rows: a row each; else one result in several reports
            for j, x in enumerate(xs):
                mine = [at[j]] if len(xs) == len(at) else list(at)
                self.of[x] = [i for i, _ in mine]
                for r in mine:
                    self.row.setdefault(r, x)

    def merge(self, first, second, n1, n2):
        """Lab event second, of n2 rows, merged into first, of n1."""
        self.rows[first] = [*(self.rows.pop(first, None) or [(first, j) for j in range(n1)]),
                            *(self.rows.pop(second, None) or [(second, j) for j in range(n2)])]
        self.joined[first] = [*self.joined.get(first, []), second, *self.joined.pop(second, [])]

    def _later(self, x, r):
        """Whether point x has its own date fixed by an edit later than r."""
        n, field, k = x
        m = (self.labs[n].get(edits.EDITED_DAY) or {}).get(("" if field == "pts" else "t") + str(k))
        return bool(m) and m["id"] > r["id"]

    def _move(self, r, items, bare, was, to):
        """The lab events items and their results moved, each result once; all of it worked out first."""
        held = {x for x, of in self.of.items() if any(i in items for i in of)} | set(bare)
        t = {i: moved(self.t[i], was, to) for i in items}
        p = {x: moved(self.p[x], was, to) for x in held if not self._later(x, r)}
        self.t.update(t)
        self.p.update(p)
        self.by.update(dict.fromkeys(p, r["id"]))

    def apply(self, into, details, hidden):
        """into: {merged-in event: the event it's in}; details: the records', hidden ones left out; hidden: those of the
        lab events hidden. Sets the new times. -> (the made-up lab days, the ids of the lab days changed, {edit id: the
        ids it changed, or None for one not applied})."""
        self.by = {}   # point -> the edit that moved it last
        root = lambda i: into.get(i, i)   # noqa: E731
        home = {c: i for i, e in self.ev.items() if e["k"] == "lab" and str(i) in details for c in details[str(i)].get("ids") or []}
        was_home, out = dict(home), {}
        dated = {h["id"] for _, _, hs in self.dates for h in hs}
        items = [i for i, e in self.ev.items() if e["k"] == "labitem"]
        points = collections.defaultdict(list)
        for x, of in self.of.items():
            for i in of:
                points[i].append(x)
        stays = lambda i, r: bool(points[i]) and all(self._later(x, r) for x in points[i])   # noqa: E731
        along = lambda i, h: (i not in dated and self.own.get(i) not in dated - {h}   # noqa: E731  (merged into h, the same day's)
                              and _day(self.imported.get(i, self.t[i])) == _day(self.imported.get(h, self.t[h])))

        def leave(i):   # off its lab day's day: a lab day of its own
            home[i] = ("new", self.ev[i].get("imp"), _day(self.t[i]))
        for r, value, hits in self.dates:
            ids = []
            for h in (h["id"] for h in hits):
                try:
                    to, was = value["t"], self.t[h]
                    if edits._parse(to) is None:
                        raise ValueError("no time")
                    if self.ev[h]["k"] == "lab":
                        mine = [i for i in items if home.get(root(i), self.own.get(i)) in (h, root(h))
                                and (self.own.get(i) == h or root(h) == h and along(i, h))]
                        go = [i for i in mine if not stays(i, r)]
                        ids.append(h)
                        if mine and not go:   # (each has a later date of its own: nothing left for it to move)
                            out[r["id"]] = ids
                            continue
                        self._move(r, go, self.bare.get(h, ()), was, to)
                        self.t[h] = to
                        ids += go
                        for i in mine:
                            if i not in go and i in home and _day(self.t[i]) != _day(to):
                                leave(i)
                    else:
                        ids.append(h)
                        if stays(h, r):
                            out[r["id"]] = ids
                            continue
                        self._move(r, [h, *(i for i in self.joined.get(h, ()) if along(i, h))], (), was, to)
                        self.t[h] = to
                        a = home.get(h)
                        if isinstance(a, tuple):
                            leave(h)
                        elif a is not None and not any(x != h and y == a for x, y in home.items()):
                            self.t[a] = moved(self.t[a], was, to)
                            ids.insert(0, a)
                        elif a is not None and _day(self.t[a]) != _day(to):
                            leave(h)
                except (TypeError, ValueError, KeyError, AttributeError, OverflowError):   # (#1190: listed as not applied)
                    continue
                for i, a in was_home.items():   # back on its own lab day's day, it's listed there
                    if isinstance(home.get(i), tuple) and _day(self.t[a]) == _day(self.t[i]):
                        home[i] = a
                out[r["id"]] = ids
        self._copies(root, details, hidden)
        made = self._days(home, was_home, details)
        self._times(root, home, {**{str(i): hidden[str(i)] for i in self.ev if str(i) in hidden},
                                 **{str(i): details[str(i)] for i in self.ev if str(i) in details}}, details, hidden)
        for i, e in self.ev.items():
            if self.t[i] != e.get("t"):
                e["t"] = self.t[i]
        return made, {str(i) for i in [*was_home.values(), *home.values()]}, out

    def _copies(self, root, details, hidden):
        """A hidden lab event's result that is an exact copy (as crossmatch.copies has it) of one shown is at its time."""
        shown = lambda x: any(str(root(i)) in details for i in self.of[x])   # noqa: E731
        by = collections.defaultdict(lambda: ([], []))
        for x in self.of:
            n, field, k = x
            s = self.labs[n]
            p = [*s[field][k], *[None] * 6]
            said = (crossmatch._num(p[1]), str(p[5] or "").strip()) if field == "pts" else " ".join(str(p[1] or "").split())
            by[(field, s.get("name"), s.get("unit") or "", str(p[0]), said)][not shown(x)].append(x)
        for seen, off in by.values():
            for x in off:
                n, field, k = x
                one = [y for y in seen if self.labs[y[0]].get("imp") != self.labs[n].get("imp") and self._pairs_ok(x, y)]
                if one:
                    y = next((y for y in one if y not in self.by), one[0])
                    self.p[x] = self.p[y]
                    self.by.pop(x, None)
                    if y in self.by:
                        self.by[x] = self.by[y]

    def _pairs_ok(self, x, y):
        (sa, a), (sb, b) = ((self.labs[n], (n, field, k)) for n, field, k in (x, y))
        if x[1] == "pts" and not ranges.agree(*(crossmatch.said(self.labs[n]["pts"][k]) for n, _, k in (x, y))):
            return False
        return not self.apart or crossmatch.pair_hash(*crossmatch.keys_for(
            crossmatch.result_key(sa, a[2], a[1]), sa.get("imp"), crossmatch.result_key(sb, b[2], b[1]), sb.get("imp"))) not in self.apart

    apart = frozenset()   # the pairs the person said aren't the same result (crossmatch.not_same)

    def _days(self, home, was_home, details):
        """The lab days made up for the lab events that left theirs; home then says each one's."""
        used, made = set(self.ev), {}
        for i, a in home.items():
            if not isinstance(a, tuple):
                continue
            if a not in made:
                nid = edits.SYNTH_BASE + 2 * max(x[0]["id"] for x in self.dates)
                while nid in used:
                    nid += 2
                used.add(nid)
                made[a] = {"id": nid, "k": "lab", "imp": a[1], "t": self.t[i], "title": edits.common.lab_day_title(0), "sub": "",
                           "synthetic": True, edits.IDENT: [f"result_day_day:{nid}"]}
                details[str(nid)] = {"type": "labday", "ids": []}
                self.t[nid] = self.t[i]
            was = details[str(was_home[i])]
            details[str(was_home[i])] = {**was, "ids": [c for c in was["ids"] if c != i]}
            home[i] = made[a]["id"]
            details[str(home[i])]["ids"].append(i)
        return list(made.values())

    def _times(self, root, home, held, details, hidden):
        """The results' new times, in their series, and where each row of a lab event is found: its own import and day
        (edits.ROWS_FROM), for one merged in, or whose result isn't on the lab event's day."""
        for i, e in self.ev.items():
            d = held.get(str(i))
            if e["k"] != "labitem" or not isinstance(d, dict) or not isinstance(d.get("rows"), list):
                continue
            at, folded = [], [[self.ev[c].get("imp"), self.t[c]] for c in self.joined.get(i, ())]
            for c, j in self.rows.get(i) or [(i, j) for j in range(len(d["rows"]))]:
                x = self.row.get((c, j))
                t = self.p[x] if x is not None and _day(self.p[x]) != _day(self.t[c]) else self.t[c]
                at.append(None if c == i and _day(t) == _day(self.t[i]) else [self.ev[c].get("imp"), t])
                if at[-1] and at[-1] not in folded and not any(f[0] == at[-1][0] and _day(f[1]) == _day(t) for f in folded):
                    folded.append(at[-1])
            if any(at) or edits.ROWS_FROM in d:
                (details if str(i) in details else hidden)[str(i)] = {**d, edits.ROWS_FROM: at}
            if folded:
                e[edits.FOLDED] = folded
        bare = {x: i for i, xs in self.bare.items() for x in xs}
        on = {x: next((home[root(i)] for i in self.of.get(x, ()) if root(i) in home), root(bare[x]) if x in bare else None) for x in self.p}
        for x, of in self.of.items():   # 0: all its reports hidden (crossmatch.unlisted)
            if of and not any(str(root(i)) in details for i in of):
                on[x] = 0
        touched = {on[x] for x in self.by} - {0, None}
        days = {_day(self.p[x]) for x, d in on.items() if d in touched}
        there = collections.defaultdict(set)   # each day's lab days: one's results are its own without a mark
        for t, d in [*((self.t.get(d), d) for d in on.values()), *((self.p[x], d) for x, d in on.items())]:
            there[_day(t)].add(d or None)
        on = {x: d for x, d in on.items() if d is not None and _day(self.p[x]) in days and (d == 0 or len(there[_day(self.p[x])] - {None}) > 1)}
        for n, field in {x[:2] for x in [*self.by, *on]}:
            s, pre = self.labs[n], "" if field == "pts" else "t"
            marks = s.get(edits.EDITED_DAY) if isinstance(s.get(edits.EDITED_DAY), dict) else {}
            got = []
            for k, p in enumerate(s[field]):
                m, x = marks.get(pre + str(k)), (n, field, k)
                if x in self.by:
                    first = m["t"] if m else str(p[0])
                    m, p = {"id": self.by[x], "was": _day(first), "t": first}, [self.p[x], *p[1:]]
                got.append((p, m, on.get(x)))
            got.sort(key=lambda y: str(y[0][0]) if isinstance(y[0], list) and y[0] else "")
            s[field] = [y[0] for y in got]
            for name, c in ((edits.EDITED_DAY, 1), (edits.ON_DRAW, 2)):
                if new := {**{k: m for k, m in (s.get(name) or {}).items() if k.startswith("t") != bool(pre)},
                           **{pre + str(k): y[c] for k, y in enumerate(got) if y[c] not in (None, {})}}:
                    s[name] = new
                else:
                    s.pop(name, None)
