"""Waiting for you (needs-a-look 1, F3): what Sanguity can't settle on its own and waits on a person for, in one list,
each kind found by a small reader of its own. Nothing here changes anything: each item is settled where it always was,
by a route that already exists, and is gone from the list once it is.

  imports   an import left at its preview, to save or cancel (jobs.recent, state "preview": every one, the latest read
            again as GET .../jobs?state=preview does), not one with nothing in it, new or already here (nothing(), as
            the page's sgNothing, #534), with the portal whose first pull it is while connected sources are on.
            Saved or cancelled where it's reviewed (POST .../jobs/{id}/confirm, .../discard).
  portals   a connected source that needs you (connections.for_profile): its access ended ("needs reconnect"), or it
            warns (failing, stale). Only while connected sources are on (settings.connected_sources): off, none is
            listed and the connections aren't read, whatever the table holds.
  result    possibly the same lab result from two imports: crossmatch's own pairs, the records' "possible" list, each
            by crossmatch's own ref (what POST /api/profiles/{pid}/same takes). Decided there, kept in same_results.
  payment   possibly the same payment from two imports (oop._same_payments): one counted once on evidence ("dup",
            counted_once true), or one with no evidence, counted twice until a person says ("twin"). Answered on Costs,
            a mark {"same": true | false} (PUT .../costs/mark, kept in cost_marks); a mark of another field (an HSA
            tag) is no answer, so the payment stays listed.
  visit     the same appointment from two imports (needs-a-look 3, #1671; owner decision 17, the strict rule): two
            records of one kind among visit, stay, procedure and imaging, from different imports, each starting at
            a time of day (not a date alone, crossmatch._when), at the same minute (as instants when both carry an
            offset, else as written, crossmatch.same_time's reading with no window), titled alike as
            labmap.same_name reads two names (evened out alike, with the same single letters and specimens:
            "Blood transfusion" isn't "Plasma transfusion", "Hepatitis B screening" isn't "Hepatitis screening"),
            and not one record twice (one key: Merge can't tell them apart). One item a
            pair, by the keyed hash of both keys (lookmarks.target("event", a, b), either order), the older
            import's first. Settled by Merge with… (edits merge: the other leaves the records) or "Not the same"
            (say(), kept in lookmarks.py by both keys, so it stays through a re-import, an import's Undo and
            Export everything). crossmatch.py says why nothing looser is asked.
  claim     (listed as a "visit" of the claim's own kind, and settled the same ways) one claim that arrived in two kinds
            of file (an insurer's own and a spreadsheet, or typed in: their keys' format differs), so Costs counts it
            twice until it's merged: the same day, the same amounts billed and owed, and a provider with a word that
            tells it apart in common (oop.named). Two claims of one format have claim numbers to tell them apart.
  part      a payment matched to nothing that may have paid part of a claim's share: less than what's left of it, dated
            in the days a payment is matched in, to a payee alike (oop._rounds). Sanguity can't tell it from another
            payment, so Costs counts both until a person says: one item a payment, with the nearest claim in time not
            answered yet. Settled by a mark {"claim": id} (PUT .../costs/mark: that part is paid, oop._left) or "No"
            (say(), "not_same_visit", kept in lookmarks.py by the payment's key and the claim's) or, of every claim, a mark
            {"claim": 0}. In "same" and its count, with how many in "parts": the page lists them in a section of their own.
  units     (needs-a-look 4, #1648) a test's results in a unit with no exact conversion to its chart's, named for it
            (units.name_apart, from records._assemble) and not yet chosen for: one item per (test, unit). Answered here
            (choose_unit): kept apart or the same unit written another way (unitchoices.py, which moves the records'
            revision), or another test (a lab name match, labmap.set_matches); taken back with Ask again, or the
            match's Undo.
  dates     a record or a day of lab results dated where no record can be: ahead of today (after today and a day's
            slack for a time zone ahead, as importers.ahead_of_today), before the person's birth date (a day's slack,
            only with a birth date), or on or before 1900-01-01 (a placeholder like 0001-01-01 or 1900-01-01).
            A day of results whose first carries an offset says when that is ("at"): its viewer may see it on the day
            beside. 1970-01-01 is never one: it's the day a missing time reads as, and a real day too. One item per record and
            per (import, day) of lab results, never per result; corrected with an edit (edits.py) or the import undone,
            or answered "The date is right" (needs-a-look 2, #1671: say(), kept in lookmarks.py): a record by its key
            (edits.key_of), a day of results result by result (each by its point key, crossmatch.point_key), so an
            answer stays through a re-import, an import's Undo and Export everything, and a result added to that day
            later is asked about on its own. Your answers ("said") lists them, each to take back (Ask again).

Imports and portals are read each time: jobs and connections change without the records' revision. The others
are read from the records the page loads (records.page, cached per records revision), and what they find
is kept per profile for (the records' revision, the answers' revision, the birth date, today): the birth date is a
setting, which doesn't move the revision, nor does an answer (nothing in the records changes: lookmarks.rev), and
"ahead of today" moves with the day. A list kept is read again from the records page kept (records.page), never by
putting the records together again (records.assemble).

Each section lists at most LISTED items (results, payments and visits LISTED each, so none pushes another off); its
count is of them all (crossmatch lists its own pairs up to its LISTED). Visit pairs, too, are counted as found, and at
most PAIRS_MOST (5,000) are found: the visit pairs not answered "not the same", so past it the count stops at 5,000.
They're found first come, first served, each (kind, title) in the order the records first list it, so a file of
thousands of copies of one appointment can hold other pairs back until its pairs are answered or its import undone.
Each item's ref is a keyed hash (security.pepper_mac) of what identifies it, so it names the item across reads
without saying what it is (lookmarks.ref: an answer to a record's date is found by the same hash).
"""
import bisect, collections, itertools, json, re, threading
from datetime import date, timedelta, timezone

from . import connections, crossmatch, csvmap, edits, jobs, labmap, lookmarks, oop, person, records, settings, unitchoices, units
from .importers import common

LISTED = 500         # items listed per section, at most; the counts are of every one
TOO_EARLY = "1900-01-01"
NEVER = "1970-01-01"   # the day a time of 0 reads as: never an item
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


ref = lookmarks.ref   # the item's ref: a keyed hash of its kind and what identifies it, 32 hex


def _label(data, imp):
    """What the page calls an import: its own name, else its source's label."""
    x = (data.get("imports") or {}).get(str(imp)) or {}
    return x.get("name") or x.get("label") or ""


# ---------------------------------------------------------------- possibly the same result

def same_results(data):
    """The records' possible matches still undecided (crossmatch.apply's "possible"), one item per pair."""
    def side(x):
        return {"label": _label(data, x.get("imp")), "t": x.get("t"), "value": x.get("value"), "unit": x.get("unit")}
    return [{"ref": p["ref"], "kind": "result", "name": p["a"].get("name"), "a": side(p["a"]), "b": side(p["b"])}
            for p in data.get("possible") or [] if isinstance(p, dict) and isinstance(p.get("a"), dict) and isinstance(p.get("b"), dict)]


# ---------------------------------------------------------------- possibly the same payment

def same_payments(data, said):
    """Each payment that may be another one (its "dup" or "twin", oop.annotate) and that no mark of the profile's
    (said: oop.marks) answers with "same"."""
    pays = (data.get("oop") or {}).get("payments") or []
    rows = (data.get("outOfPocket") or {}).get("payments") if isinstance(data.get("outOfPocket"), dict) else None
    rows = rows if isinstance(rows, list) else []
    by_i = {p.get("i"): p for p in pays if isinstance(p, dict)}

    def row(i):
        return rows[i] if isinstance(i, int) and 0 <= i < len(rows) and isinstance(rows[i], dict) else {}

    out = []
    for p in pays:
        if not isinstance(p, dict):
            continue
        other = p.get("dup") if p.get("dup") is not None else p.get("twin")
        if other is None or "same" in (said.get(p.get("key")) or {}) or other not in by_i:
            continue
        o, r = by_i[other], row(p.get("i"))
        out.append({"ref": ref("payment", p["key"]), "kind": "payment", "key": p["key"], "amount": oop._money(r.get("amount")),
                    "payee": r.get("payee"), "d": r.get("d"), "counted_once": p.get("dup") is not None,
                    "a": {"label": _label(data, p.get("imp")), "src": oop.SRC_LABELS.get(p.get("src"), "")},
                    "b": {"label": _label(data, o.get("imp")), "src": oop.SRC_LABELS.get(o.get("src"), ""), "d": row(other).get("d")}})
    return out


def part_payments(data, said=frozenset()):
    """Each payment that may have paid part of a claim's share ("part" in the module's docstring), oldest first: [{"ref",
    "kind": "part", "key" (the payment's), "amount", "payee", "d", "claim": {"event", "title", "d", "owe", "left"}}]. said:
    the targets answered "not the same" (lookmarks.said). Each looks through its provider's claims from the nearest back,
    at most oop.MAX_PARTS of them and oop.MAX_LOOKS in all."""
    o, costs = data.get("oop") or {}, {c.get("id"): c for c in data.get("costs") or [] if isinstance(c, dict)}
    rows = (data.get("outOfPocket") or {}).get("payments") if isinstance(data.get("outOfPocket"), dict) else None
    rows = rows if isinstance(rows, list) else []
    open_ = [(day, s, c) for s in o.get("claims") or [] if s.get("counted") and (c := costs.get(s["id"])) and (day := oop._day(c.get("d"))) is not None]
    pays = [(p, rows[p["i"]]) for p in o.get("payments") or [] if p["i"] < len(rows) and p.get("claim") is None and p.get("bill") is None
            and p.get("dup") is None and not p.get("premium") and not p.get("noClaim") and "\x1e" not in p["key"]]
    if not open_ or not pays:
        return []
    open_.sort(key=lambda x: (x[0], -x[1]["id"]))
    found, asked, looks = {}, set(), oop.MAX_LOOKS
    for of, to in oop._rounds():
        by_word = collections.defaultdict(list)
        for x in open_:
            for w in to(x[2].get("prov") or x[2].get("title")):
                by_word[w].append(x)
        days = {w: [x[0] for x in v] for w, v in by_word.items()}
        for p, r in pays:
            d, amount, best = oop._day(r.get("d")), oop._money(r.get("amount")), None
            if d is None or amount <= 0 or p["i"] in asked:
                continue
            for w in of(r.get("payee")):
                if w not in by_word:
                    continue
                lo, hi = bisect.bisect_left(days[w], d - oop.MATCH_AFTER), bisect.bisect_right(days[w], d + oop.MATCH_BEFORE)
                for day, s, c in reversed(by_word[w][max(lo, hi - oop.MAX_PARTS):hi]):
                    looks -= 1
                    if looks < 0:
                        break
                    at = (abs(d - day), s["id"])
                    if best and at >= best[0]:
                        if day <= d:   # none after it is nearer
                            break
                        continue
                    if s["counted"] - amount >= 0.01 and "\x1e" not in s["key"] and (t := lookmarks.target("payment", p["key"], s["key"])) not in said:
                        best = (at, t, s, c)
            if best:
                _, t, s, c = best
                asked.add(p["i"])
                found.setdefault(t, {"ref": t, "kind": "part", "key": p["key"], "amount": amount, "payee": r.get("payee"), "d": r.get("d"),
                                     "claim": {"event": s["id"], "title": c.get("title"), "d": c.get("d"), "owe": s["owe"], "left": s["counted"]}})
    return sorted(found.values(), key=lambda x: (str(x["d"]), x["ref"]))


# ---------------------------------------------------------------- possibly the same visit (needs-a-look 3)

VISITS = ("visit", "stay", "procedure", "imaging")   # the kinds one appointment arrives as (design §5.2, item 5)
PAIRS_MOST = 5000   # visit pairs found at most, and counted (the module's docstring): copies of one appointment can't fill memory


def _start(t):
    """(the minute as written, the instant's minute in UTC or None without an offset) of a start with a time of day,
    each "YYYY-MM-DDTHH:MM"; None for a date alone (crossmatch._when: a bare date, or 00:00:00 or 12:00:00 with no
    offset, as importers write a date with no time, common.iso) or what isn't a time."""
    w = crossmatch._when(t)
    if not w or w[2]:
        return None
    dt = w[1]
    utc = dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="minutes") if dt.tzinfo else None
    return dt.replace(tzinfo=None).isoformat(timespec="minutes"), utc


def _pairs(members):
    """The pairs of one (kind, labmap.name_key of its title)'s records [(record, _start's)] that start in the same
    minute, from two imports: (a, its key, b, its key), a the older import's (the lower import id, as
    crossmatch._imp_order keeps a point). One record a key in each minute (one record twice is one: the older
    import's, Ruling 4), none whose key holds the hash's separator (lookmarks.ref joins the two keys with it, so two
    pairs could hash as one, an answer to one silencing the other). Only pairs that are ones are gone through, never
    one import's records with each other, so a file of thousands of copies of one appointment costs what it finds."""
    slots = collections.defaultdict(dict)   # ("written" | "instant", the minute) -> {key: (record, offset)}
    for e, (written, utc) in sorted(members, key=lambda m: m[0]["imp"]):
        k = edits.key_of(e)
        if not isinstance(k, str) or "\x1e" in k:
            continue
        slots[("written", written)].setdefault(k, (e, utc is not None))
        if utc:
            slots[("instant", utc)].setdefault(k, (e, False))   # (both with an offset: compared as instants)
    for (how, _), got in slots.items():
        if len(got) < 2:
            continue
        # as written, two that both carry an offset are compared as instants instead: only one without pairs here
        imps = collections.defaultdict(lambda: ([], []))   # import -> (records that pair here with any, with one without an offset only)
        for k, (e, off) in got.items():
            imps[e["imp"]][1 if how == "written" and off else 0].append((k, e))
        order = sorted(imps)
        for i, ia in enumerate(order):
            for ib in order[i + 1:]:
                (pa, oa), (pb, ob) = imps[ia], imps[ib]
                for (ka, a), (kb, b) in itertools.chain(itertools.product(pa, pb + ob), itertools.product(oa, pb)):
                    yield a, ka, b, kb


def same_visits(data, said=frozenset()):
    """Two records of one appointment from two imports (the strict rule, owner decision 17; the module's docstring),
    one item per pair, oldest first: [{"ref", "kind": "visit", "k", "title", "t", "a": {"event", "label"}, "b": {"event",
    "label"}}], a the older import's record (Merge… opens it). said: the pairs answered "not the same" (lookmarks.said's
    targets), left out. One pass over the events, grouped by (kind, title as labmap.same_name reads it:
    labmap.name_key), each group by the minute it starts; at most PAIRS_MOST pairs found (the module's docstring)."""
    groups = collections.defaultdict(list)
    for e in data.get("events") or []:
        if (not isinstance(e, dict) or e.get("hidden") or e.get("k") not in VISITS
                or not isinstance(e.get("imp"), int) or isinstance(e["imp"], bool) or not isinstance(e.get("title"), str)
                or not (title := labmap.name_key(e["title"]))[0] or (at := _start(e.get("t"))) is None):
            continue
        groups[(e["k"], title)].append((e, at))
    found = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        for a, ka, b, kb in _pairs(members):
            r = lookmarks.target("event", ka, kb)
            if r in said or r in found:
                continue
            found[r] = {"ref": r, "kind": "visit", "k": a["k"], "title": a["title"], "t": a.get("t"),
                        "a": {"event": a.get("id"), "label": _label(data, a["imp"])},
                        "b": {"event": b.get("id"), "label": _label(data, b["imp"])}}
            if len(found) >= PAIRS_MOST:
                break
        if len(found) >= PAIRS_MOST:
            break
    return sorted(found.values(), key=lambda x: (str(x["t"]), x["ref"]))


def same_claims(data, said=frozenset()):
    """Two Costs rows that may be one claim from two kinds of file (the module's docstring), one item per pair, oldest
    first, shaped as same_visits' items; said as its. At most PAIRS_MOST pairs, only pairs that are ones gone through."""
    events = {e.get("id"): e for e in data.get("events") or [] if isinstance(e, dict) and not e.get("hidden")}
    groups = collections.defaultdict(lambda: collections.defaultdict(list))   # (day, billed, owed, a word) -> {(format, import): [(import, key, event)]}
    for c in data.get("costs") or []:
        e = events.get(c.get("id")) if isinstance(c, dict) else None
        if e is None or not isinstance(e.get("imp"), int) or isinstance(e["imp"], bool) or not _day(c.get("d")) or oop._money(c.get("billed")) <= 0:
            continue
        k = edits.key_of(e)
        if not isinstance(k, str) or "\x1e" in k:
            continue
        for w in oop.named(c.get("prov") or c.get("title")):
            groups[(_day(c["d"]), oop._cents(oop._money(c["billed"])), oop._cents(oop._money(c.get("owe"))), w)][(k.split(":")[0], e["imp"])].append((e["imp"], k, e))
    found = {}
    for by in groups.values():
        for one, two in itertools.combinations(by, 2):
            if one[0] == two[0] or one[1] == two[1]:   # one format, or one import: never gone through row by row
                continue
            for x, y in itertools.product(by[one], by[two]):
                (ia, ka, a), (ib, kb, b) = sorted((x, y), key=lambda m: m[:2])
                r = lookmarks.target("event", ka, kb)
                if r in said or r in found:
                    continue
                found[r] = {"ref": r, "kind": "visit", "k": a.get("k"), "title": a.get("title"), "t": a.get("t"),
                            "a": {"event": a.get("id"), "label": _label(data, ia)}, "b": {"event": b.get("id"), "label": _label(data, ib)}}
                if len(found) >= PAIRS_MOST:
                    return sorted(found.values(), key=lambda x: (str(x["t"]), x["ref"]))
    return sorted(found.values(), key=lambda x: (str(x["t"]), x["ref"]))


# ---------------------------------------------------------------- dates that can't be right

def _day(t):
    d = str(t or "")[:10]
    return d if _DAY.match(d) else None


def _results(s):
    """A series' results and text results, each a list with its time first."""
    return (p for k in ("pts", "txt") if isinstance(s.get(k), list) for p in s[k] if isinstance(p, list) and p)


def _why(birth, today):
    """Why no record can have a day, as a function of the day: "too_early", "before_birth", "ahead", or None (the
    module's docstring). birth: the birth date ("" for none); today: a date."""
    after = (today + timedelta(days=1)).isoformat()
    before = None
    if _day(birth):
        try:
            before = (date.fromisoformat(birth) - timedelta(days=1)).isoformat()
        except (ValueError, OverflowError):   # a birth date of 0001-01-01 has no day before it
            before = None

    def why(d):
        if d == NEVER:
            return None
        if d <= TOO_EARLY:
            return "too_early"
        if before and d < before:
            return "before_birth"
        return "ahead" if d > after else None
    return why


WRONG_DAY = {"too_early": "That date is before 1900.", "before_birth": "That date is before the birth date.",
             "ahead": "That date is after today."}


def check_day(db, pid, uid, day):
    """edits.EditError where a result's date can't be fixed to day (#1671): not a date, or one dates() would list."""
    if w := _why(person.of(settings.merged(db, pid, uid))["birthDate"], date.today())(edits.valid_day(day)):
        raise edits.EditError(WRONG_DAY[w])


def dates(data, birth, today, said=frozenset()):
    """Each record, and each import's day of lab results, dated where none can be (the module's docstring), oldest
    first. birth: the birth date ("" for none); today: a date; said: the answers "the date is right" (lookmarks.said's
    targets), whose records and results are left out (a day whose results all are, with them)."""
    why = _why(birth, today)

    def imp_of(imp):
        return {"id": imp, "label": _label(data, imp)}

    out, lab_days = [], {}
    for e in data.get("events") or []:
        if not isinstance(e, dict) or e.get("hidden") or (d := _day(e.get("t"))) is None:
            continue
        if e.get("k") in ("lab", "labitem"):   # their results are the items, per import and day
            if e.get("k") == "lab":
                lab_days.setdefault((e.get("imp"), d), e.get("id"))
            continue
        if (w := why(d)) and (r := ref("date", edits.key_of(e))) not in said:
            out.append({"ref": r, "kind": e.get("k"), "title": e.get("title"), "t": d, "n": 1,
                        "why": w, "event": e.get("id"), "imp": imp_of(e.get("imp"))})
    results, at = collections.Counter(), {}   # at: a day's first result with an offset (its viewer may see it on the day beside)
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or s.get("watch"):
            continue
        for p in _results(s):
            if (d := _day(p[0])) and why(d) and not (said and lookmarks.target("result", crossmatch.point_key(s, p)) in said):
                k = (s.get("imp"), d)
                results[k] += 1
                if edits._OFFSET.search(str(p[0])):
                    at[k] = min(at.get(k, str(p[0])), str(p[0]))
    for (imp, d), n in results.items():
        out.append({"ref": ref("date-lab", imp, d), "kind": "lab", "title": "Lab results", "t": d, "n": n, "why": why(d),
                    "event": lab_days.get((imp, d)), "imp": imp_of(imp), **({"at": at[(imp, d)]} if (imp, d) in at else {})})
    out.sort(key=lambda x: (x["t"], x["ref"]))
    return out


def points(data, imp, day, said=frozenset()):
    """The point keys (crossmatch.point_key) of import imp's lab results on day, those not answered (said: as dates'),
    in order, once each: what "the date is right" of that day answers."""
    out = {}
    for s in data.get("labs") or []:
        if isinstance(s, dict) and not s.get("watch") and s.get("imp") == imp:
            for p in _results(s):
                if _day(p[0]) == day and (k := crossmatch.point_key(s, p)) not in out and lookmarks.target("result", k) not in said:
                    out[k] = None
    return list(out)


# ---------------------------------------------------------------- results in a unit Sanguity can't convert (needs-a-look 4, #1648)

TARGETS_MOST = units.TARGETS_MOST   # (Owner question 7; patched in tests)


def unit_items(data):
    """(#1648) Each test's results in a unit it can't be converted from to its chart's, named for it (units.name_apart)
    with no choice made: [{"ref", "test", "unit", "loinc", "name", "to_unit", "n", "imports": [{id, label}], "first",
    "last", "may_alias", "targets": [{name, unit}]}], by test and unit. ref: ref("unit", unitchoices.ident(test, code),
    unit_key, test: two charts by one code are two items, review M1). targets: the tests charted (not a watch's, a visit's Vitals or one named for its unit) whose first series'
    unit is this one or a power of ten from it, never a molar mass (needs-a-look 5, review M2), TARGETS_MOST by name (Owner question 7)."""
    labs = [s for s in data.get("labs") or [] if isinstance(s, dict)]
    groups = {}
    for s in labs:
        a = s.get(units.ASKED)
        if isinstance(a, dict) and isinstance(a.get("test"), str) and not a.get("chosen"):
            groups.setdefault((a["test"], common.unit_key(s.get("unit"))), []).append(s)
    if not groups:
        return []
    out = []
    for (test, uk), ss in groups.items():
        s0, a = ss[0], ss[0][units.ASKED]
        days = sorted(d for s in ss for p in _results(s) if (d := _day(p[0])))
        imps = sorted({s["imp"] for s in ss if isinstance(s.get("imp"), int) and not isinstance(s["imp"], bool)})
        targets = units.unit_targets(labs, test, s0["unit"], TARGETS_MOST)
        out.append({"ref": ref("unit", unitchoices.ident(test, a.get("code")), uk, test), "test": test, "unit": s0["unit"].strip(),
                    "loinc": a.get("code"), "name": s0["name"], "to_unit": a["to"],
                    "n": sum(1 for s in ss for _ in _results(s)), "imports": [{"id": i, "label": _label(data, i)} for i in imps],
                    "first": days[0] if days else None, "last": days[-1] if days else None,
                    "may_alias": units.may_alias(units._canon(s0), s0["unit"], a["to"]), "targets": targets})
    return sorted(out, key=lambda x: (x["test"].casefold(), x["unit"].casefold()))


def _said(db, pid):
    """Your answers: Waiting for you's (lookmarks.listing) and the unit choices (unitchoices.listing), newest first."""
    return sorted(lookmarks.listing(db, pid) + unitchoices.listing(db, pid),
                  key=lambda x: (x["at"] or 0, x["kind"] == "unit", x["id"]), reverse=True)


# ---------------------------------------------------------------- read from the records, kept

_cache, _cache_lock = {}, threading.Lock()   # pid -> {"key", "part"}, at most records.CACHED_PROFILES, as records' own


def records_part(db, pid, uid):
    """{"rev", "units" (needs-a-look 4), "same" (results, then payments, then visits, then claims, then parts), "dates", "counts": {"units",
    "same", "dates"}, "said" (Your answers: _said)} of profile pid, read from its records; kept per (the records'
    revision, the answers' revision, the birth date, today): a unit choice moves the records' revision. With no records,
    the answers alone, read each time (Ask again still works once every import is undone)."""
    got = records.page(db, pid)
    if got is None:
        return {"rev": "", "units": [], "same": [], "dates": [], "counts": {"units": 0, "same": 0, "dates": 0}, "said": _said(db, pid)}
    key, birth, today = _key(db, pid, uid, got[1])
    with _cache_lock:
        hit = _cache.get(pid)
        if hit and hit["key"] == key:
            _cache[pid] = _cache.pop(pid)   # most recently used last
            return hit["part"]
    part = _found(db, pid, json.loads(got[0]), got[1], birth, today)
    with _cache_lock:
        _cache.pop(pid, None)
        _cache[pid] = {"key": key, "part": part}
        while len(_cache) > records.CACHED_PROFILES:
            _cache.pop(next(iter(_cache)))
    return part


def _key(db, pid, uid, rev):
    """(what a list found in the records is kept by, the birth date, today) for the records at revision rev."""
    birth, today = person.of(settings.merged(db, pid, uid))["birthDate"], date.today()
    return (rev, lookmarks.rev(db, pid), birth, today.isoformat()), birth, today


def _found(db, pid, data, rev, birth, today):
    """records_part's answer, worked out from the records data at revision rev."""
    said = lookmarks.said(db, pid)
    results, pays = same_results(data), same_payments(data, oop.marks(db, pid))
    visits = same_visits(data, said.get("not_same_visit", frozenset()))
    claims = same_claims(data, said.get("not_same_visit", frozenset()))
    parts = part_payments(data, said.get("not_same_visit", frozenset()))
    found = dates(data, birth, today, said.get("date_ok", frozenset()))
    asked = unit_items(data)   # (needs-a-look 4, #1648)
    return {"rev": rev, "units": asked[:LISTED], "same": results[:LISTED] + pays[:LISTED] + visits[:LISTED] + claims[:LISTED] + parts[:LISTED],   # none pushes another off
            "dates": found[:LISTED], "counts": {"units": len(asked), "same": len(results) + len(pays) + len(visits) + len(claims) + len(parts), "dates": len(found)},
            "parts": len(parts), "said": _said(db, pid)}


# ---------------------------------------------------------------- answers

GONE = "That isn't waiting for you any more. Reload the page."
TOO_MANY = f"That day has more than {lookmarks.MOST:,} results, too many to answer at once."


class Gone(Exception):
    """What was answered isn't listed now (answered meanwhile, corrected, its import undone): 409, GONE."""


class TooMany(Exception):
    """A day of more results than lookmarks.MOST: 400, TOO_MANY."""


def say(db, pid, who, kind, ref):
    """An answer of who's ({"id", "username"}) to the item ref that Waiting for you lists now (records_part's, the first
    LISTED of its section): "date_ok", the date is right, of a date that can't be right ("dates"); "not_same_visit", not
    the same, of the same visit twice ("same", kind "visit"; needs-a-look 3), or a payment that didn't pay part of a claim
    (kind "part", by both keys). A record is answered by its key
    (edits.key_of, checked to hash back to ref), a day of lab results result by result (points(), less those answered),
    one batch (lookmarks.write), a pair of records by both keys (lookmarks.target("event", a, b), checked to hash back
    to ref). Call inside the transaction that writes it: the list and the records page are read as kept (never
    assembled again). Returns (the answer's first row id, how many rows, the item's title as kept); raises Gone or
    TooMany."""
    part = records_part(db, pid, who["id"])
    listed = (part["dates"] if kind == "date_ok"
              else [x for x in part["same"] if x.get("kind") in ("visit", "part")] if kind == "not_same_visit" else [])
    x = next((x for x in listed if x["ref"] == ref), None)
    got = records.page(db, pid) if x else None
    if got is None:
        raise Gone()
    data = json.loads(got[0])
    if x["kind"] == "part":   # a payment and a claim, by both keys
        cl = next((s for s in (data.get("oop") or {}).get("claims") or [] if s["id"] == x["claim"]["event"]), None)
        keys = [("payment", x["key"], cl["key"])] if cl and lookmarks.target("payment", x["key"], cl["key"]) == ref else []
        x, label = {"title": x["claim"]["title"], "t": x["claim"]["d"]}, f"{_day(x['d']) or ''} {x['payee'] or ''}"   # (the payment's day, then its payee)
    elif kind == "not_same_visit":   # two records of one appointment, by both keys
        by = {e.get("id"): e for e in data.get("events") or [] if isinstance(e, dict)}
        a, b = by.get(x["a"]["event"]), by.get(x["b"]["event"])
        keys = [("event", edits.key_of(a), edits.key_of(b))] if a is not None and b is not None else []
        if keys and (keys[0][1] == keys[0][2] or lookmarks.target(*keys[0]) != ref):
            keys = []
        label = x["a"]["label"]
    elif x["kind"] == "lab":   # a day of an import's lab results
        found = points(data, x["imp"]["id"], x["t"], lookmarks.said(db, pid).get(kind, frozenset()))
        if len(found) > lookmarks.MOST:
            raise TooMany()
        keys = [("result", k, None) for k in found]
        label = x["imp"]["label"]
    else:
        e = next((e for e in data.get("events") or [] if isinstance(e, dict) and e.get("id") == x["event"]), None)
        keys = [("event", edits.key_of(e), None)] if e is not None else []
        if keys and lookmarks.target("event", keys[0][1]) != ref:
            keys = []
        label = x["imp"]["label"]
    if not keys:
        raise Gone()
    mid, n = lookmarks.write(db, pid, who, kind, keys, {"title": x["title"], "t": x["t"], "why": x.get("why"), "label": label})
    if not n:
        raise Gone()
    return mid, n, lookmarks._cut(x["title"], lookmarks.TITLE_MAX)   # (as kept: the activity log's title)


def fix_date(db, pid, who, ref, day, days=None, mins=None):
    """Fix the day of all lab results of a Waiting for you date item (kind 'lab'), creating one result_day edit per
    result under one batch (needs-a-look 8, #1671): day, the day they're to show on; days, mins: how far that is from
    the item's time ("at"), as its viewer sees both (dates.js dayShift; edits.day_shift). They move together, as far
    each. Call inside the transaction that writes them. Returns
    (first edit's id, edit ids (none for a result back on its own day), results moved, day); raises edits.EditError, Gone or TooMany."""
    check_day(db, pid, who["id"], day)
    part = records_part(db, pid, who["id"])
    x = next((x for x in part["dates"] if x["ref"] == ref), None)
    if x is None or x.get("kind") != "lab":
        raise Gone()
    data = records.assemble(db, pid) or {}
    imp, old_day = x["imp"]["id"], x["t"]
    said_ok = lookmarks.said(db, pid).get("date_ok", frozenset())
    days, mins = edits.day_shift(x.get("at") or old_day, day, days, mins)
    items, seen = [], set()
    for s in data.get("labs") or []:
        if not isinstance(s, dict) or s.get("watch") or s.get("imp") != imp:
            continue
        for field in ("pts", "txt"):
            for idx, p in enumerate(s.get(field) or []):
                if not (isinstance(p, list) and p) or _day(p[0]) != old_day:
                    continue
                orig_t, k = str(crossmatch.imported(s, idx, field)[0]), crossmatch.result_key(s, idx, field)
                if k in seen or lookmarks.target("result", k) in said_ok:
                    continue
                seen.add(k)
                was = {"name": units.test_of(s), "t": orig_t, "value": crossmatch._shown(p),
                       "unit": s.get("unit") or "", "imp": imp}
                items.append((k, was, edits.moved_by(orig_t, edits.shifted(p[0], days, mins))))
    if not items:
        raise Gone()
    if len(items) > lookmarks.MOST:
        raise TooMany()
    ids = edits.add_result_day_batch(db, pid, who["id"], items, day)
    return ids[0] if ids else None, ids, len(items), day


def forget(db, import_id):
    """What an import's Undo forgets of Waiting for you's (history.undo, inside its transaction): the spreadsheet
    columns its review matched (csvmap.forget) and the unit choices it made (unitchoices.forget, needs-a-look 4, #1648),
    each unless another import was read with them since. Answers stay: they're the profile's, as edits are. Returns how
    many were forgotten."""
    return csvmap.forget(db, import_id) + unitchoices.forget(db, import_id)


NOT_OFFERED, NO_TARGET = unitchoices.NOT_OFFERED, unitchoices.NO_TARGET   # (needs-a-look 5: an import's review says them too)


class NotOffered(Exception):
    """A unit choice the item doesn't offer (the same unit where may_alias refuses it), or another test not among its
    targets: 400, its words."""


def choose_unit(db, pid, who, ref, choice, target=None):
    """who's choice ({"id", "username"}) for the unit item ref that Waiting for you lists now (records_part's "units", the
    first LISTED): "apart" or "alias" kept (unitchoices.write; the records' revision moved, as they're named or joined by
    it), or "other": the results charted as target, one of the item's targets, by a lab name match for each name, unit
    and source they came under in this unit (labmap.charted_as, by unit_key), their saved results re-filed
    (labmap.set_matches, which moves the revision; undone as any match is). Call inside the transaction that writes it;
    nothing is put together again. Returns ({"id"} or {"change", "results"}, the item); raises Gone or NotOffered."""
    x = next((x for x in records_part(db, pid, who["id"])["units"] if x["ref"] == ref), None)
    if x is None:
        raise Gone()
    if choice == "alias" and not x["may_alias"]:
        raise NotOffered(NOT_OFFERED)
    if choice == "other":
        if target not in {t["name"] for t in x["targets"]}:
            raise NotOffered(NO_TARGET)
        uk = common.unit_key(x["unit"])
        idents = [i for i in labmap.charted_as(db, pid, x["test"]) if common.unit_key(i[2]) == uk]
        if not idents:
            raise Gone()
        try:
            out = labmap.set_matches(db, pid, idents, target, who)
        except labmap.Refused as e:
            raise NotOffered(str(e)) from None
        return {"change": out["change"], "results": out["results"]}, x
    cid = unitchoices.write(db, pid, who, x["test"], x["loinc"], x["unit"], choice, x["to_unit"])
    records._bump(db, pid)   # (#1909, in the transaction) the records are named or joined by it
    return {"id": cid}, x


# ---------------------------------------------------------------- imports and portals, read each time

def nothing(job):
    """A preview with nothing in it, new or already here (#534; nav.js sgNothing's rule): it isn't waiting for anyone."""
    dup = job.get("duplicates") if isinstance(job.get("duplicates"), dict) else {}
    watch = dup.get("watch") if isinstance(dup.get("watch"), dict) else {}
    scan = job.get("scan") if isinstance(job.get("scan"), dict) else {}
    return (job.get("new") is False and not job.get("stale") and not job.get("choices") and not job.get("possible")
            and not job.get("columns")   # (#1383) a lab spreadsheet waiting for column matching
            and not scan.get("rows") and not scan.get("unread")   # (#1672) a scanned read's values and lines not read are to check
            and not any(dup.get(k) for k in ("events", "results", "other"))
            and not any(isinstance(n, (int, float)) and n > 0 for n in watch.values()))


def _connections(db, pid):
    """The profile's connections, or [] while connected sources are off (then not read at all)."""
    return connections.for_profile(db, pid) if settings.connected_sources() else []


def imports(db, pid, conns=None, until=None):
    """The imports left at their preview, newest first, not those with nothing in it: each job as GET .../jobs gives it,
    with "question": "review" and "conn": {id, source} of the live connection whose first pull it is, or None.
    conns: the profile's connections as _connections gives them (read here when not given). until: jobs.recent's."""
    live = [c for c in (_connections(db, pid) if conns is None else conns) if c["state"] != "disconnected"]
    out = []
    for job in jobs.recent(db, pid, state="preview", until=until):
        if nothing(job):
            continue
        c = next((c for c in live if c["first_job"] == job["id"]), None)
        out.append({**job, "question": "columns" if job.get("columns") else "review",
                    "conn": {"id": c["id"], "source": c["source"]} if c else None})
    return out


def portals(db, pid, conns=None):
    """The connected sources that need you: [{id, source, ended (its access ended), warning (what's wrong, or None)}];
    [] while connected sources are off."""
    if not settings.connected_sources():
        return []
    return [{"id": c["id"], "source": c["source"], "ended": c["state"] == "needs reconnect",
             "warning": (c["warning"] or {}).get("text")}
            for c in (connections.for_profile(db, pid) if conns is None else conns)
            if c["state"] != "disconnected" and (c["state"] == "needs reconnect" or c["warning"])]


# ---------------------------------------------------------------- the list and its count

SECTIONS = ("imports", "portals", "units", "same", "dates")


def listing(db, pid, uid):
    """What's waiting for you on profile pid: {"rev", "imports", "portals", "units" (needs-a-look 4: results in a unit
    Sanguity can't convert, unit_items), "same", "parts" (how many of same's count are part_payments'), "dates", "counts": {each section, "total"}, "said": {"items": Your
    answers (the first LISTED: look marks and unit choices), "n"}} (GET /api/profiles/{pid}/look). The connections are
    read once, and only while connected sources are on."""
    part = records_part(db, pid, uid)
    conns = _connections(db, pid)
    got = {"imports": imports(db, pid, conns), "portals": portals(db, pid, conns)}
    counts = {"imports": len(got["imports"]), "portals": len(got["portals"]), **part["counts"]}
    counts["total"] = sum(counts[k] for k in SECTIONS)
    return {"rev": part["rev"], **got, "units": part["units"], "same": part["same"], "parts": part.get("parts", 0), "dates": part["dates"], "counts": counts,
            "said": {"items": part["said"][:LISTED], "n": len(part["said"])}}


def count(db, pid, uid):
    """How many are waiting: {"total", "by": {each section}}, listing()'s own counts (Add's badge)."""
    counts = listing(db, pid, uid)["counts"]
    return {"total": counts["total"], "by": {k: counts[k] for k in SECTIONS}}


# Household's (#1671): a number a profile, kept until what it's worked out from changes. Never in records' 4-profile cache
# nor in _cache (as household's digest and whats_new's counts): opening Household mustn't push out the profile someone
# has open.
_totals = {}   # pid -> (_key's, {"units", "same", "dates"}), under _cache_lock


def total(db, pid, uid, held=None, until=None):
    """count()'s total, for Household. held: the records Household put together just now, if it did ({"key": (records_rev,
    created), "data"}): used while they're as they were then, rather than put together a second time. The waiting imports
    are read as the list reads them (jobs.recent: one read before the records changed is read again, once), but none is
    read again after until (a time.monotonic()): one not read again yet counts as waiting, though it may have nothing
    in it by now (nothing()), so the number can be too high until the list is opened or Household loads again."""
    with records._snapshot(db):
        r = db.execute("SELECT records_rev, created FROM profiles WHERE id=?", (pid,)).fetchone()
        at = (r["records_rev"], r["created"])
        key, birth, today = _key(db, pid, uid, records._rev(at))
        with _cache_lock:
            kept = _totals.get(pid)
        if kept and kept[0] == key:
            counts = kept[1]
        else:
            if held and held.get("key") == at:
                data = held["data"]
            else:
                body = records.cached_body(pid, at)
                data = json.loads(body) if body else (records.assemble(db, pid) or {})
            counts = _found(db, pid, data, key[0], birth, today)["counts"]
            with _cache_lock:
                _totals[pid] = (key, counts)
    conns = _connections(db, pid)
    return sum(counts.values()) + len(imports(db, pid, conns, until)) + len(portals(db, pid, conns))


def forget_total(pid=None):
    """Drop what's kept for a profile (records.forget calls it), or for all."""
    with _cache_lock:
        if pid is None:
            _totals.clear()
        else:
            _totals.pop(pid, None)
