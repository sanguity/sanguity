"""Whether a schedule line may remind where it is once something has changed the medications, and what's said of that (phone mode only): after a file's
import, its undo, a correction of the person's and its taking back, and the stop of a medication of their own. A wrong reminder can harm, and so can one that's
missing without a word: so it's decided here alone, whatever moved the line there (phone_undo), by comparing how things were with how they are (told).

- A line that reminds now and didn't is paused, and that's said; but not one that the person resumed, nor one that what's undone had stopped or paused, with
  its medication of the same records again: that one runs again, and that's said.
- One that's under a medication with none of the records it was set on, or whose records are two medications by now, or where that can't be read, is paused,
  and that's said. Records that came in under one name are one medication.
- One whose medication has another name by now, with a record it was set on, runs on, and that's said; but not where the person renamed all of it, nor where
  an undo gives all that's left the name it had before that import.
- One that reminded and doesn't is said.
- One that by any of this would take a dose logged in another time zone from the time it counts for, which would then be asked for again, counts from a later
  day, and that's said (phone_zones.unopened).
- What else is set on a medication (a dose, a side effect, supply settings) and is under another name than it was is said with the line, or alone.

"It" is what each was set on, by its records (phone_undo._set_on). What the person resumes, or saves with changes, is set anew on the medication it's under
(set_anew).
"""
import collections

from . import clock, phone_undo, plainwords, records

NOTES = 20   # said at once, the rest counted
MOST = 400   # a sentence's characters (phone_review.NOTE)


def told(db, pid, was, how, memory=None, named=None, own=(), but=(), will=False):
    """The one place that says whether a schedule line may remind where it is by now, in the transaction of whatever changed the medications: how things were
    (was: phone_undo.hanging()'s) is compared with how they are.
    - A line that reminds now and didn't is paused; so is one that's under a medication none of whose records it was set on, or whose records are two
      medications by now, or where that can't be read. Records that came in under one name are one medication.
    - But one that the change being undone had stopped or paused runs again, as it was left and with its medication made of the same records (memory:
      {its id: [(those records, its print as it was left)]}), or as its own medication's stop was put right (own: that one's key).
    - What's under another name than it was, or no longer with the record it was set on, is said, and every line that stops, is paused or runs again; not
      what went along with a whole medication that the person renamed, or that an undo gives the name it had before that import (named: {a record's id: it}).
    how: "own" (the person's correction), "import" or "undo"; will: in words of before it's done, where it's only tried.
    -> (notes: [(how many lines it says are paused, the words)], the lines it stopped or paused: [[id, its medication's records, print]], what moved: _moves')."""
    lost, rows = set(), phone_undo._hanging(phone_undo._rows_kept(db, pid))
    if not (rows or was.rows) or (meds := phone_undo.readable(lambda: phone_undo.medicines(db, pid, lost))) is None:
        return [], [], {}
    now = phone_undo._State(db, meds, lost, rows, more=phone_undo._ids(was.sets), called=phone_undo._called(db, pid) if was.lost else ())
    notes, pause, again = compared(db, was, now, how, memory, named, own, will, but)
    from . import medications, phone, phone_review, phone_zones, settings
    had, at, today = {x["key"] for x in was.rows.values()}, int(clock.time()), settings.local_now(db, phone.person_id(db)).date().isoformat()
    over = lambda i: (now.rows["med_reminders", i]["body"].get("until") or "9999") < today   # noqa: E731  (one that had ended keeps the moment it did: phone_zones.still_off)
    for i in pause:   # (one that comes to another medication, or another to it, was none of that one's until now: what's logged for that stood on no time of it)
        r0, key = was.rows.get(("med_reminders", i)), now.rows["med_reminders", i]["key"]
        _switched(db, pid, i, 1, changed=at if not over(i) and r0 and was.med(("med_reminders", i), r0) and (r0["key"] == key or key not in had) else None)
    for i in again:
        _switched(db, pid, i, 0, changed=None if over(i) else at)
    now.rows.update({("med_reminders", i): {**now.rows["med_reminders", i], "paused": i in pause} for i in (*pause, *again)})
    left = phone_undo.readable(lambda: phone_zones.unopened(db, pid, was, now)) or {}
    for i, (body, m, said) in left.items():
        _switched(db, pid, i, None, body)
        if said:   # (which of its lines, where there's room)
            for which in (f", {phone_review._scheduled(body)},", ""):
                words = f"The schedule of {phone_review.quoted(_name(m))}{which}{said.replace(' It counts', ' counts', 1)}"
                if len(words) <= MOST:
                    break
            notes.append((0, words))
    if pause or again or left:
        records._bump(db, pid)
    left, stopped = {i: r for i, r in phone_undo._rows_kept(db, pid)["med_reminders"].items()} if was.rows else {}, []
    for (t, i), r in was.rows.items():
        if t == "med_reminders" and i in left and not r["paused"] and (left[i]["paused"] or _ran(was, (t, i), r) and not now.able((t, i), now.rows.get((t, i), r))):
            stopped.append([i, sorted(medications.ids_of(m) if (m := was.med((t, i), r)) else ()), phone_undo._of(t, left[i])])
    return notes, stopped, phone_undo._moves(was.rows, now.rows)


def _ran(state, at, row):
    """Whether the row at ((table, id)) is a schedule line that reminded, as far as could be told."""
    return at[0] == "med_reminders" and not row["paused"] and (not state.ok or state.able(at, row))


def _whose(state, m, of, came, unread, moved=False):
    """Why what a row was set on (of: _set_on's; None: nothing says) may not be medication m: "doubt" (it can't be read), "another" (none of it is
    m's) or "two" (it's more than one medication by now); None where it's m. came: {record's id: the key it came in under}; moved: whether the row has
    just come to m by itself, which says nothing of it with none left of the records it was set on."""
    from . import medications
    if m is None or medications.is_own(m["key"]):
        return None
    if of is None:
        return "doubt" if moved else None
    ids, known = [*(m.get("shown") or medications.ids_of(m)), *m.get("within", ())], [x for x in of[2:] if x not in unread]
    seen = [i for i in ids if i not in unread]
    if len(known) < len(of) - 2 or len(seen) < len(ids) and not phone_undo._its([*of[:2], *known], seen, came):
        return "doubt"
    where = {**state.within, **state.where}
    if not phone_undo._its([*of[:2], *known], ids, came) or moved and not any(x in where for x in known):
        return "another"
    names = [medications.med_key(x) if isinstance(x, str) else came.get(x) for x in known]
    return "two" if len(set(names)) > 1 and len({where[x]["key"] if x in where else k for x, k in zip(known, names)}) > 1 else None


def compared(db, was, now, how, memory=None, named=None, own=(), will=False, but=()):
    """told()'s of how things were and are (phone_undo._State), or will be (will), with nothing changed: (its notes, the lines to pause, those to run
    again). but: the keys of the medications whose lines that go are said elsewhere (phone_undo._Plan._bared)."""
    from . import medications
    asit = {**now.came, **was.came} if how == "import" else {**was.came, **now.came}   # (the name each came in under, but by this import's own word)
    names = {**was.came, **was.where, **now.where}
    unread = phone_undo._unread(db, was.sets.values(), names, now.lost) | {x for x in was.lost if x not in names}   # (one that couldn't be read, and goes)
    seen, back = _Seen(was, now, unread), how != "own" or memory is not None   # (back: a file's, or what's taken back, can bring what can't be seen)
    says, pause, again, gone = _Says(will), [], [], {}
    due = {at for at, r in now.rows.items() if _ran(now, at, r)}
    called = phone_undo.lost_names(was, now) if was.lost else {}
    parted = any(x[0] is None for i, x in was.called.items() if now.called.get(i) != x)   # (a join has gone, so another can count by that, or takes effect or no longer)
    part = lambda r: any(now.rows[x]["key"] == r["key"] for x in due)   # noqa: E731  (whether there's more of a line's schedule that goes on)
    for at, r in sorted(now.rows.items(), key=lambda x: (list(phone_undo.BY_MED).index(x[0][0]), x[0][1])):
        r0, line = was.rows.get(at), at[0] == "med_reminders"
        if r0 is None and (how != "undo" or not line):   # (what the change itself brings)
            continue
        m0, m, of = r0 and was.med(at, r0), now.med(at, r), was.sets.get(at)
        records_ = (of or ())[2:]
        # what's gone and the person had made one with it: one that's joined into another counts only for what was set on that one
        its = {i: x["key"] for i, x in was.joined(m["key"], now.where).items() if i in records_ or i not in now.within} if m else {}
        came = {**asit, **its}
        moved = r0 is not None and (m0["key"] != m["key"] if m0 and m else r0["key"] != r["key"])
        ran, runs = r0 is not None and _ran(was, at, r0), at in due
        # as what's undone had left it: not what the hiding of another medication's record did
        held = line and next((x for x in (memory or {}).get(at[1], ()) if (r0 is None or x[1] == r0["print"]) and (how != "own" or seen.changed & {*x[0]})), None)
        # beside what can't be read, a change of it can't be seen
        blind = runs and (was.lost or now.lost) and (seen.unsure & {*records_} or _whose(now, m, of, came, unread)) and (back or seen.changed & {*records_, *seen.unsure})
        # one whose medication couldn't be seen before either, for what can't be read, and has gone with the change
        lost = m0 is m is None and r0 is not None and bool(was.lost) and of != [] and (
            moved or r["key"] in called or parted or was.lost - now.lost and (of is None or {0, *was.lost} & {*records_}))
        if not (moved or ran != runs or held or blind or lost or seen.differ(m0, m)):
            continue
        name0 = _name(m0) if m0 else None
        if m is None:   # there's no such medication any more
            words = [*called.values(), *(x for x, _ in was.called.values())]
            under, until = _worded(at, r, of, words) or r["at"], (_set_as(m0, of, asit) or name0) if m0 else moved and _worded(at, r0, of, words)
            if lost and not until or how == "undo" and not moved and m0:   # (nothing tells how the one it was under was called, if it was another)
                if at[0] in ("med_reminders", "med_doses"):
                    its_ = gone.setdefault(name0 or under, {})
                    its_[at[0]] = its_.get(at[0], True) and r.get("mine", False)
                    if ran and r0["remind"] and not r0["body"].get("asneeded"):
                        its_["rang"] = True
            elif moved and until:
                says.goes(at, r, until, under, none=True)
            if ran and name0 not in gone:
                says.stops(name0 or r["body"].get("name") or r["at"], r0, part(r0))
            continue
        if m.get("hidden") and (m0 is None or m0.get("hidden")):   # (seen neither before nor after)
            continue
        ids, left = {*medications.ids_of(m)}, {x for x in (medications.ids_of(m0) if m0 else ()) if x in now.where}
        whole = not was.ok or how != "import" and left and left == ids and all((named or {}).get(x, m["key"]) == m["key"] for x in left)   # (all of it went along)
        why, why0 = (_whose(*x, came, unread, y) and _whose(*x, asit, unread, y)   # (by either name)
                     for x, y in (((now, m, of), moved and not whole), ((was, m0, of), False)))
        exact = held and not why and ids == {*held[0]} and (not moved or bool(held[0])) or m["key"] in own and runs and not ran
        stop = runs and not exact and bool(why or not ran)
        if stop:
            pause.append(at[1])
        elif exact and r["paused"]:
            again.append(at[1])
        able = line and now.able(at, r)
        off = able and (stop or not runs and not exact)   # (it's paused, whoever did that)
        name = _set_as(m0, of, asit) or name0 or (of[1] if of else r["body"].get("name")) or _name(m)
        key = medications.med_key(name if name != name0 else m0["name"])   # (a strength typed in may be any words)
        if why and (stop or held or why != why0 or moved and (why == "doubt" or not whole)):
            if why == "doubt":
                says.doubt(at, r, name, _name(m), off)
            elif why == "two":
                says.two(at, r, list(_names(was, now, records_, asit).values()), _name(m), off)
            else:
                same = key == m["key"] and not (moved and phone_undo._its(of or ["", ""], ids, came))
                says.goes(at, r, name, _name(m), off, had=moved and m["key"] in was.by, away=name0, same=same, check=True)
        elif moved and not whole:
            says.goes(at, r, name, _name(m), off, had=m["key"] in was.by, away=name0)
        elif stop or held and off:
            says.line("held" if held or r0 and r0["paused"] else "had", at, r, _name(m), True)
        elif not exact and not moved and not (how == "import" and any(x in ids for x in records_)) and (went := [
                now.where[x]["name"] for x in records_ if x in now.where and x in was.where and was.where[x]["key"] == r["key"] != now.where[x]["key"]]):
            says.stays(at, r, _name(m), went, off)
        elif not exact and not moved and its.keys() & {*records_} and not {*ids, *m.get("within", ())} & {*records_} and key != m["key"]:
            says.goes(at, r, name, _name(m), off)   # (none is left of what it was set on: the person had made that one with this)
        if exact and able and not ran:
            says.line("again", at, r, _name(m))
        if ran and not runs and not off:
            says.stops(name0 or name, r0, part(r0))
    for at, r in was.rows.items():   # (a line that goes)
        if at not in now.rows and _ran(was, at, r) and (m := now.med(at, r)) and not m.get("hidden") and m["key"] not in but:
            says.stops(_name(m), r, part(r))
    for name, what in gone.items():
        says.gone(name, what)
    return says.notes(), pause, again


def _name(m):
    """A medication's name as its page has it: one of the person's own with its strength."""
    from . import phone_meds
    return phone_meds.called(m)


def _worded(at, r, of, words):
    """The name that the row at ((table, id)) is kept by, as it's worded where it was set (of: _set_on's), in itself or in words; None where it's in none."""
    from . import medications
    if at[0] == "journal":
        return r["at"]
    return next((x for x in (of[1] if of and of[0] == r["key"] else None, r["body"].get("name"), *words) if x and medications.med_key(x) == r["key"]), None)


class _Seen:
    """What can be seen to differ between was and now (phone_undo._State): changed, the records that are in another medication, or hidden or shown, or in
    doubt by now or no longer. unsure: those whose medication can't be told, now (unread) or then."""

    def __init__(self, was, now, unread):
        def at(state, i):
            return i in state.where and (state.where[i]["key"], state.where[i].get("hidden"), i in state.where[i].get("away", ()))
        self.ok, self.unsure = was.ok, unread | {*was.lost}
        self.changed = {*was.lost} ^ {*now.lost} | {i for i in {**was.where, **now.where} if at(was, i) != at(now, i)}

    def differ(self, m0, m):
        """Whether m isn't of the records that m0 was of, or shows others of them."""
        from . import medications
        if m0 is None or m is None:
            return m0 is not m if self.ok else m is not None
        return {*medications.ids_of(m0)} != {*medications.ids_of(m)} or m0.get("shown") != m.get("shown")


def _names(was, now, ids, came):
    """{the key of a medication by now: its name} of what a row was set on (ids), also of one that's joined into another; by the name it came in under for
    what's gone."""
    from . import medications
    where = {**now.within, **now.where}
    return {where[x]["key"] if x in where else medications.med_key(x) if isinstance(x, str) else came.get(x):
            where[x]["name"] if x in where else x if isinstance(x, str) else was.titles.get(x, "") for x in ids if x}


def _set_as(m, of, came):
    """The name to say what was set on of (_set_on's) by, that's under medication m until now: m's, where all of m is what it was set on; else the one it was
    set under. None where nothing says that."""
    from . import medications
    if not of:
        return None
    names = {medications.med_key(x) if isinstance(x, str) else came.get(x) for x in of[2:]}
    return m["name"] if m and all(came.get(i) in names for i in medications.ids_of(m)) and medications.ids_of(m) else of[1]

UNWORDED = "a schedule"   # (a line that has no words of its own)


class _Says:
    """told()'s sentences: what's alike is said together, by its schedule lines and how many doses and entries there are. will: before it's done."""

    def __init__(self, will):
        self.will, self.all = will, {}   # {(the words before what it is, as parts: a name is (name,); those after it): {"lines", "n", "paused"}}

    def _add(self, at, r, head, off=False, after="", to=None, was=()):
        """to: the name of the medication a paused line is under now, where that's what is said of it; was: what it was set for or when, as head is, if that isn't it."""
        into = self.all.setdefault((tuple(head), after), {"lines": [], "n": collections.Counter(), "paused": [], "to": to, "was": was})
        if at[0] == "med_reminders":
            from . import phone_review
            until = r["body"].get("until")   # (the days before a change have a line of their own that has ended: med_reminders.keep_before)
            into["paused" if off else "lines"].append(phone_undo.readable(lambda: phone_review._scheduled(r["body"]) + (f" until {phone_review._date(until)}" if until and not plainwords.no_end(until) else "")) or UNWORDED)
        else:
            into["n"][at[0]] += 1

    @staticmethod
    def _each(names):
        """These names as parts of a sentence, the first three."""
        out = [(x,) for x in names[:3]] + ([f"{len(names) - 3:,} more"] if len(names) > 3 else [])
        return [y for n, x in enumerate(out) for y in ((" and " if n == len(out) - 1 else ", ") if n else "", x)]

    def goes(self, at, r, name, to, off=False, had=False, away=None, same=False, check=False, none=False):
        from . import medications
        be = "will then be" if self.will else "is now"
        if same:
            where = [f" {be} under another medication of that name"]
        elif medications.med_key(name) == medications.med_key(to):
            it = [f" {be} under it again"] if name == to else [f" {be} under ", (to,), " again"]   # (another strength of it, by now)
            where = [*it, ", and no longer under ", (away,)] if away else it
        else:
            where = [f" {be} under ", (to,), ", which isn't among your medications" if none else (", which you already have" if self.will else ", which you already had") if had else ""]
        self._add(at, r, ["What was set for ", (name,), *where], off, "Check that it belongs there." if check else "")

    def two(self, at, r, parts, to, off):
        """parts: the names of the medications by now that it was set on as one. (With one name among them it's as for that one, and nothing where it's still under it.)"""
        names, be = list(dict.fromkeys(parts)), "will then be" if self.will else "is now"
        if names == [to]:
            if off:
                self._add(at, r, ["The schedule of ", (to,)], off, to=to)
            return
        was = ["for ", (names[0],)] if len(names) == 1 else ["when ", *self._each(names), " were one medication"]
        self._add(at, r, ["What was set ", *was, f" {be} under ", (to,)], off, "Check then that it belongs there." if self.will else "Check that it belongs there.", to, was)

    def doubt(self, at, r, name, to, off):
        from . import medications
        self._add(at, r, ["Some of your records can't be read, so it isn't certain that what was set for ", (name,), *([" still belongs under it"] if medications.med_key(to) == medications.med_key(name) else [" belongs under ", (to,)])], off, "Check it.")

    def stays(self, at, r, name, went, off):
        self._add(at, r, ["What was set for ", (name,), f" stays under it, though the record it was set on {'will then be' if self.will else 'is now'} called ", *self._each(list(dict.fromkeys(went)))], off)

    def line(self, what, at, r, name, off=False):
        be = {"had": "had stopped, and won't start again by itself" if self.will else "had stopped, and isn't started again by itself",
              "held": "will stay paused" if self.will else "stays paused", "again": "will run again" if self.will else "runs again"}[what]
        self._add(at, r, ["The schedule of ", (name,), f" {be}"], off)

    def stops(self, name, r, part):
        rings = bool(r["remind"]) and not r["body"].get("asneeded")
        be = "stop" if self.will and rings else "stops" if self.will else "have stopped" if rings else "has stopped"
        self.all.setdefault((("Part of the schedule of " if part else "The schedule of ", (name,), f"{' and its reminders' if rings else ''} {be}."), None), None)

    def gone(self, name, what):
        """what: {the table of what stays: whether the person made all of it; "rang": True where a line of it reminded}."""
        does = "goes too" if self.will else "isn't among your medications any more"
        if "med_reminders" not in what:
            its = "Its logged doses stay"
        elif "med_doses" in what:
            its = "The schedule you made for it and its logged doses stay" if what["med_reminders"] else "Its schedule and logged doses stay"
        else:
            its = "The schedule you made for it stays" if what["med_reminders"] else "Its schedule stays"
        rang = "" if not what.get("rang") else ", but its reminders stop" if self.will else ", but its reminders have stopped"
        self.all.setdefault((((name,), f" {does}. {its}{rang}."), None), None)

    @staticmethod
    def _names(parts, to, most, other):
        """Parts of a sentence with their names in quotes: that of the medication it's under now at most `most` characters, any other `other`."""
        from . import phone_review as pr
        return "".join(pr.quoted(y[0], most if to in (None, y[0]) else other) if isinstance(y, tuple) else y for y in parts)

    def _paused(self, x, n, most, other, will):
        """What's said of the paused lines of x, each in quotes (n: how many at most, 0 for their number alone), and what to do about them. other: as most is, for the names
        it had before (_names); None where those are left to the sentence after it."""
        from . import phone_review as pr
        k = len(x["paused"])
        what = f"The schedule{'s' if k > 1 else ''} {pr._first([pr.quoted(y, MOST) for y in x['paused']], n)}" if n and UNWORDED not in x["paused"] else f"{k:,} {phone_undo.WORDS['med_reminders'][k > 1]}"
        said, it, there = f"{what} {'will be' if will else 'is' if k == 1 else 'are'} paused", "it" if k == 1 else "them", "If it belongs there" if k == 1 else "If they belong there"
        if not x["to"]:
            return " ".join([said, "until you resume", it]) + "."
        under, they = pr.quoted(x["to"], most), "it" if k == 1 else "they"
        where = [they, "will then be under", under] if will else [f"{they}'{'s' if k == 1 else 're'} under", under, "now"]
        if x["was"] and other:
            where = [they, "was" if k == 1 else "were", "set", self._names(x["was"], x["to"], most, other) + ", and", *where]
        where[0] = where[0].capitalize()
        return ". ".join([said, " ".join(where), " ".join([f"{there}, open that medication and resume", it])]) + "."

    def notes(self):
        """[(how many paused lines it's of, the words)], those with one first, each at most MOST characters: of names and lines too long for that, less
        is said, never of what's paused. That comes before all else in it. What's done is cut as it was beforehand, in the longer words."""
        from . import phone_review as pr
        out = []
        for (head, after), x in self.all.items():
            to = x and x["paused"] and x["to"] or None
            for most, n, other in ((80, 3, 80), *([(80, 3, 40), (80, 3, 24)] if to else []), (80, 1, 24), (40, 1, 24), (24, 0, 24), (24, 0, None)):   # (what it was called gives way first)
                apart = to and other and len(x["was"]) > 2   # (what they were called is said of the paused one)
                said = self._names(("What else was set while they were one", *head[-2:]) if apart else head, to, most, other or 24)
                longer = 0
                if x is not None:
                    lines = len(x["lines"])
                    what = ([pr._first(x["lines"], n) if n else f"{lines:,} {phone_undo.WORDS['med_reminders'][lines > 1]}"] if lines else []) + [f"{k:,} {phone_undo.WORDS[t][k > 1]}" for t, k in x["n"].items()]
                    rest = f"{said}{': ' if what else ''}{'; '.join(what)}." + (f" {after}" if after else "")
                    said = " ".join(filter(None, [x["paused"] and self._paused(x, n, most, other, self.will), rest if what or not x["paused"] or not x["to"] else ""]))
                    if x["paused"] and not self.will:
                        longer = len(self._paused(x, n, most, other, True)) - len(self._paused(x, n, most, other, False)) + (len("will then bethen ") - len("is now") if what and to else 0)
                if len(said) + longer <= MOST:
                    break
            out.append((len(x["paused"]) if x else 0, said))
        return sorted(out, key=lambda x: not x[0])


def listed(notes, stays=None):
    """An answer's notes in the review's form (phone_review: {"open", "said", "read"}), the paused ones first, at most NOTES and one that counts the rest. notes:
    told()'s; stays: what an undo leaves (_Plan.said)."""
    notes = [*(x for x in notes if x[0]), *([(0, stays)] if stays else []), *(x for x in notes if not x[0])]
    out, rest = [said for _, said in notes[:NOTES]], notes[NOTES:]
    if rest:
        n = sum(x[0] for x in rest)
        out.append(f"And {len(rest):,} more like {'this' if len(rest) == 1 else 'these'}" + (f", with {n:,} {'schedule' if n == 1 else 'schedules'} paused until you resume {'it' if n == 1 else 'them'}." if n else "."))
    return [{"open": True, "said": x, "read": False} for x in out]


def joined(notes):
    """listed()'s as one text, or None."""
    return " ".join(x["said"] for x in notes) or None


def _switched(db, pid, i, paused, body=None, changed=None):
    """Pause schedule line i, or have it run again (None: neither), with another body where that's given. One an import here brought or changed is still as that
    one left it. changed: the moment, which says what a dose logged in another time zone stood on, as a pause of the person's own does (phone_zones._Schedule)."""
    print_ = lambda: phone_undo._of("med_reminders", db.execute("SELECT * FROM med_reminders WHERE id=?", (i,)).fetchone())   # noqa: E731
    old = print_()
    db.execute("UPDATE med_reminders SET paused=COALESCE(?, paused), body=COALESCE(?, body), changed=COALESCE(?, changed) WHERE id=? AND profile_id=?", (paused, body and records._enc(body), changed, i, pid))
    for k, other in phone_undo._others(db, pid, None).items():
        its = [x for x in other["replaced"] if x[0] == "med_reminders" and x[2] == i and x[3] == old]
        if mine := other["brought"].get("med_reminders", {}).get(i) == old:
            other["brought"]["med_reminders"][i] = print_()
        for x in its:
            x[3] = print_()
        if mine or its:
            phone_undo._note(db, k, other)


def set_anew(db, pid, rid, anew=True):
    """The person has resumed schedule line rid, or saved it with changes: that's their word that it belongs to the medication it's under. So it's of that
    one's records from now on, and nothing that's undone later starts or stops it for what it was before. Not anew: they've paused it, so nothing undone starts it."""
    from . import medications
    others, t = phone_undo._others(db, pid, None), "med_reminders"
    r = phone_undo._rows_kept(db, pid)[t].get(rid)
    if not r or (got := phone_undo.readable(lambda: medications.whole(db, pid))) is None:
        return
    of = phone_undo._set_on({t: {rid: r}}, got[0], got[2]).get(t, {}).get(rid)
    for k, n in others.items():
        if anew and rid in (n["of"] or {}).get(t, {}) or any(x[0] == rid for x in n["stopped"]):
            n["of"] = {**(n["of"] or {}), t: {**(n["of"] or {}).get(t, {}), rid: of or []}} if anew else n["of"]
            n["stopped"] = [x for x in n["stopped"] if x[0] != rid]
            phone_undo._note(db, k, n)
    for e, v in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action IN ('rename', 'hide', 'date')", (pid,)).fetchall():
        v = phone_undo.readable(lambda v=v: records._dec(v))
        held = phone_undo.readable(lambda v=v: [x for x in v["moved"]["paused"] if x[0] != rid])
        if held is not None and held != v["moved"]["paused"]:
            v["moved"]["paused"] = held
            db.execute("UPDATE edits SET value=? WHERE id=?", (records._enc(v), e))
