"""What an import would add, before it's saved (#22): duplicates of the profile's records, found and dropped.

A parsed record is a duplicate when the profile already has one with the same source key (docs/importers.md,
"Source keys"), found by its key_hash (records.py) without decrypting the rows. A record without a key falls back
to the same importer, date, kind and content: the bodies of keyless records that earlier imports of the same format
brought are compared as they are (importers give keys nowadays, so these are few). An upload's record whose plain key
(a FHIR resource's id) another source's record holds here is given a key naming its source first, and added as its
own (#967: _own_keys).

  events      the event's key, else its body (date, kind, title...) without the id
  lab results a point is its series' key (or, without one, the series name and unit) and its time and value as
              reported; a series adds only the points the profile doesn't have. A text result is a point already
              here, and a point one, where it reads as that point (#874: _readings, its value read by the one reader
              of a number, common.value_number, and its comparator): a file read again after a reading of it changed
              between text and a number (#870's: a FHIR bound, a C-CDA's "4,5", the FHIR export's "=<5" and "1,250"
              sent as text before, as Quantities now) added its results again beside their older copies
  the rest    entries of the profile-wide lists (problems, upcoming, clinicWeights, milestones, outOfPocket.payments)
              already there, by key or by content

Duplicates are dropped, not replaced, unless their source says something else of them now (#920, "changed"): a
record whose source key names it (an event's, a list entry's: _record_key) sent again with another body, detail or
Costs row (a medication stopped, a problem resolved, a claim processed) is updated in place, whatever its kind
(change(), with what it was kept, as a sync's are, so undoing the import puts it back); lab results have their own
rule (#869, below). A lab day is kept while any of its results is new (else they couldn't be
opened) and dropped when all of them are duplicates; keeping one anyway keeps its results, and keeping a result
keeps its row and its day, holding only it (#887: not its report's other results). jobs.py re-runs importers.check()
on what's left before saving it.

A lab result already here (#846) is never dropped with what its copy here lacks: its copy in the upload is kept
("copies", not a duplicate) where it says anything of its range and flag that no copy here says (a range where there's
none, a flag, its own range where they differ: crossmatch.said, ranges.copies and ranges.agree), or where its row in
the upload's lab day is kept (a result new to the profile: another file's report of it), so that row reads its own
result's flag as every row does (#782). The page reads the copies as one result (crossmatch.copies, #825). It was
dropped with them: a spreadsheet with no range, then a C-CDA of the same results with its report's 135–145 and High,
left Labs, the Overview, the summary and share links saying 150 unflagged while the C-CDA's lab day said "Out of
range 3"; the other way round, the spreadsheet's lab day said "Out of range: None".

One rule for a result already here (#868), an upload's, a sync's and Type them in's alike (they all ask find()):
  - it's kept as a copy only with its own row: the row's labitem in the upload is kept with it, its key here or not,
    and its lab day with that; a copy the upload gives no row of its own is left out, a duplicate, never a point
    without its lab day (one was kept with its row left out by key: Type them in's "won't be saved again" saved it,
    and every lab day of its date counted it, util.js labDraws)
  - what it brings is said ("brings": "range", "flag", or "row" where it's kept only for its row), and counted as
    added, with an Undo
  - the same record sent again by its source, saying something else of its range and flag (#869: its row and its
    result's row here one record of one source, #885: the same Observation by its id, or the same report; never by a
    key scoped to a day nor a hash of the result's content, which another source's copy has too; #970: nor another
    server's or clinic's with the same ids, by the lab events' sources, _same_lab_source), isn't a copy: it's
    updated in place ("updates"), its range and flag (#877: its value too) and its row as the source gives them now
    (update(), with what each was kept, so undoing the import puts them back). A re-pull or a re-sent FHIR Observation
    with its range corrected added a copy, one result shown twice beside a drawer row reading the other's flag
  - never by an older version (_age: each result's lastUpdated, else when the two uploads say they were made): it's left as it is
    ("older"), said, with a box to update it all the same. Where nothing tells which is newer the review says so too
    ("unsure"), and each one updated has a box to leave it

  dups = find(db, pid, fmt, data)
  report(data, dups) -> {"counts", "samples", "range", "duplicates": {...}, "total"}   for the page
  trim(data, dups, keep) -> the data to save                               keep: refs of duplicates to save anyway
  update(db, pid, iid, data, dups) -> how many results here it updated, once import iid is saved
  change(db, pid, iid, data, dups, stored) -> how many records here it updated (#920), once import iid is saved
"""
import collections, functools, copy, json, re
from datetime import datetime, timezone

from . import config, crossmatch, edits, oop, ranges, records
from .importers import common
from .importers._claims import stage
from .importers._payments import BEFORE, REREAD

ROWS = records.ROWS
ITEMS_SHOWN = 500   # duplicates listed for the page, at most
SAMPLES = 3         # what's new shown on the review screen, of each kind (#282)


def _canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _body(e):
    """A record with no source key as compared for a duplicate: _bare's, not the id, import or version an export gave
    it (#1190: an export's "imp", the exporting install's import, made every one new again)."""
    return _canon(_bare(e))


def _point(p):
    """A result point's identity: its time and the value as reported (else the number)."""
    if isinstance(p, list) and p:
        shown = p[5] if len(p) > 5 and p[5] not in (None, "") else p[1] if len(p) > 1 else None
        return _canon([str(p[0]), str(shown)])
    return _canon(p)


def _text(t):
    return _canon(t[:2]) if isinstance(t, list) else _canon(t)


def _readings(t, shown, x=None):
    """A result's value as read (#874): {(its time, its comparator, its number)}, for a text result to match a point it
    reads as. Its number as imported (x, a point's), else each reading of its value as reported (shown) by the one
    reader of a number, common.value_number, whichever decimal mark its file writes ("1,250" is 1250 or 1.25, "0,500"
    0.5, "=<5" "<=" 5); none for a value that isn't a number ("Negative"). A text result here and a point it reads as
    are one result: the same file read again, its reading changed between text and a number (#870), added it again."""
    cmp = common.comparator(shown)
    xs = {x} if crossmatch._num(x) is not None else {common.value_number(shown, dc) for dc in (None, True, False)}
    return {(str(t), cmp, n) for n in xs if n is not None}


def _point_read(p):
    """_readings of a point [time, number, low, high, flag, value as reported...]."""
    return _readings(p[0], p[5] if len(p) > 5 else "", p[1] if len(p) > 1 else None) if isinstance(p, list) and p else set()


def _text_read(t):
    """_readings of a text result [time, value as reported]."""
    return _readings(t[0], t[1]) if isinstance(t, list) and len(t) > 1 else set()


def _entry(x):
    """A list entry's identity: its key, else its content, not the import an export said a payment came from
    (oop.VIA, #1190)."""
    if isinstance(x, dict) and isinstance(x.get("key"), str) and x["key"].strip():
        return "k:" + x["key"]
    return "c:" + _canon({k: v for k, v in x.items() if k != oop.VIA} if isinstance(x, dict) else x)


def _entry_before(x):
    """(#1956) A payment's key as the 0.3 reader made it, as _entry says a key; None without one."""
    return "k:" + x[BEFORE] if isinstance(x, dict) and isinstance(x.get(BEFORE), str) and x[BEFORE].strip() else None


def _labdays(data):
    """{lab day event id: [its result event ids]} (details type "labday")."""
    out = {}
    for k, d in (data.get("details") or {}).items():
        if isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list):
            out[str(k)] = [str(i) for i in d["ids"]]
    return out


def _meta_lists(data):
    """The profile-wide lists in data: {path: list}, path "problems" or "outOfPocket.payments". Not the parts an
    export's data.json has that are never stored with an import (records.SERVED: its journal, corrections... which
    export.restore puts back, #589)."""
    out = {}
    for k, v in data.items():
        if k in ROWS or k == "watch" or k in records.SERVED:
            continue
        if isinstance(v, list):
            out[k] = v
        elif isinstance(v, dict):
            out.update({f"{k}.{k2}": v2 for k2, v2 in v.items() if isinstance(v2, list)})
    return out


def _said_here(pts):
    """What the copies here of one result (pts, their points) say of its range and flag (crossmatch.said), for _brings
    to ask without reading each again: {(their range (low, high, edge) or None: any; whether flagged): one saying so}."""
    out = {}
    for o in dict.fromkeys(map(crossmatch.said, pts)):
        of = (o[0], o[1], o[3])
        out.setdefault((of, bool(o[2])), o)
        if o[:2] != (None, None):
            out.setdefault((None, bool(o[2])), o)
    return out


def _brings(here, p):
    """What point p, a copy of a result already here, says of its range and flag that none of its copies here (here:
    _said_here's) says, or None: "range" where it gives a range and each of them has none (read as one with it,
    ranges.copies, it would have that range) or another (it's another result, its report's range not theirs,
    ranges.agree, #847); else "flag" where read as one with them it would change their flag."""
    if not isinstance(p, list):
        return None
    mine = crossmatch.said(p)
    of, ranged = (mine[0], mine[1], mine[3]), mine[:2] != (None, None)
    alike = [here[k] for at in ((of,) if ranged else (of, None)) for f in (True, False) if (k := (at, f)) in here]
    if any(ranges.agree(o, mine) and ranges.copies(o, mine) == o for o in alike):   # (no other's could: another range)
        return None
    return "range" if ranged and not alike else "flag"


def _drawer(data):
    """The upload's drawer rows (crossmatch._rows), its events' ids as text (an importer's may be numbers)."""
    details = data.get("details") if isinstance(data.get("details"), dict) else {}
    return crossmatch._rows({"events": [e for e in data.get("events") or [] if isinstance(e, dict) and "id" in e],
                             "details": {str(k): d for k, d in details.items()}})


def find(db, pid, fmt, data, whole=None, source=None):
    """The duplicates in data: {"events": {event id}, "points": {series index: {point index}}, "txt": {series index:
    {index}}, "series": {series index} (wholly known, nothing in it), "meta": {path: {index}}}; "copies": {series
    index: {point index}}, its results already here that are kept with it, not duplicates (#846), each with its own row
    (#868: "at", {series index: {point index: (event id, row index)}} in the upload) and what it brings ("brings":
    {series index: {point index: "range" | "flag" | "row"}}); and "updates" (#869: _same_records), {series index: {point
    index: [{"result", "event", "row", "at"}]}}, its results already here that their source sends again, each the result
    here it updates (its id), that result's row here (its event's id and the row's index) and its own in the upload;
    "known" (#879), {labitem id: {row index}}, the upload's rows that are records here (the same Observation, whichever
    bundle it came in); "placed", {(series index, whether a text result, its index): its row}, the results new although one
    alike is here (_anothers). whole: the records the upload's rows are in, where they aren't its own (a sync's: the whole set
    read so far, a lab day grouping results across pulls). source: a sync's, its connection's server (#1021:
    _same_lab_source's also)."""
    if whole is None:   # (#967) an upload's records another source's hold the keys of here: keyed as their own first
        _own_keys(db, pid, data)
    events = [e for e in data.get("events") or [] if isinstance(e, dict)]
    keyed = {str(e["id"]): e["key"] for e in events if isinstance(e.get("key"), str) and e["key"].strip()}
    hashes = records.key_hashes(db, keyed.values())
    known = records.known_event_keys(db, pid, hashes.values())
    dup = {i for i, k in keyed.items() if hashes[k] in known}
    dup -= _others(db, pid, data, {i: k for i, k in keyed.items() if i in dup}, hashes)

    labs = [s for s in data.get("labs") or []]
    keyless = [e for e in events if str(e["id"]) not in keyed]
    keyless_labs = [s for s in labs if isinstance(s, dict) and not (isinstance(s.get("key"), str) and s["key"].strip())]
    old_events, old_series = records.keyless(db, pid, fmt) if keyless or keyless_labs else ([], [])
    if keyless:
        seen = {_body(b) for b in old_events if isinstance(b, dict)}
        dup |= {str(e["id"]) for e in keyless if _body(e) in seen}

    s_hashes = records.key_hashes(db, [s.get("key") for s in labs if isinstance(s, dict)])
    s_known = records.known_series(db, pid, s_hashes.values())
    by_name = collections.defaultdict(list)
    for s in old_series:
        by_name[(str(s.get("name")), str(s.get("unit")))].append(s)
    renamed = _coded_since(db, pid, fmt, [s for s in labs if isinstance(s, dict) and s_hashes.get(s.get("key"))
                                          and s_hashes[s["key"]] not in s_known])
    moved = _told_apart_since(db, pid, fmt, labs, {i: s_known.get(h) or renamed.get(id(s), []) for i, s in enumerate(labs)
                                                   if isinstance(s, dict) and (h := s_hashes.get(s.get("key")))})
    apart = _results_of(db, pid, set().union(*(m["own"] | m["all"] for m in moved.values())), [labs[i] for i in moved])
    another, records_here = _anothers(db, pid, data, whole or data, moved, apart)
    points, txt, empty, copies, brings, olds = {}, {}, set(), {}, {}, {}
    read = {}   # (#2041) what's here of a series, read once however many of the upload's share its key

    def stored(k, get):
        if k not in read:
            old_pts, old_txt = get()
            have_p = collections.defaultdict(list)
            for p in old_pts:   # each result here, its copies
                have_p[_point(p)].append(p if isinstance(p, list) else [])
            # (#874) a text result here that a point reads as is that result (its reading changed, #870), and a text
            # result a point here reads as
            read[k] = {"pts": have_p, "txt": {_text(t) for t in old_txt}, "said": {k: _said_here(ps) for k, ps in have_p.items()},
                       "all said": {k: {crossmatch.said(p) for p in ps} for k, ps in have_p.items()},
                       "read_t": set().union(*map(_text_read, old_txt)), "at": {str(p[0]) for p in old_pts if isinstance(p, list) and p},
                       "read_p": functools.cache(lambda: set().union(*map(_point_read, old_pts)))}
        return read[k]
    for i, s in enumerate(labs):
        if not isinstance(s, dict):
            continue
        h = s_hashes.get(s.get("key"))
        if i in moved:
            ids, said_in = moved[i]["own"] | moved[i]["unit"], moved[i]["own"] | moved[i]["all"]
            if not said_in:
                continue
            old = stored((frozenset(ids), frozenset(said_in)), lambda: _put_together(apart, ids, said_in))   # noqa: B023 (called now)
            if h in s_known:
                olds[i] = s_known[h]
        elif h and h not in s_known and renamed.get(id(s)):
            ids = tuple(renamed[id(s)])
            old = stored(ids, lambda: records.series_points(db, pid, ids))   # noqa: B023 (called now)
        elif h:
            if h not in s_known:
                continue
            old = stored(h, lambda: records.series_points(db, pid, s_known[h]))   # noqa: B023
            olds[i] = s_known[h]
        else:
            named = (str(s.get("name")), str(s.get("unit")))
            if not (same := by_name.get(named)):
                continue
            old = stored(named, lambda: ([p for o in same for p in o.get("pts") or []], [t for o in same for t in o.get("txt") or []]))   # noqa: B023
        have_p, have_t, read_t = old["pts"], old["txt"], old["read_t"]
        here = {n for n, p in enumerate(s.get("pts") or []) if _point(p) in have_p and (i, 0, n) not in another}
        said = {n: what for n in here if (what := _brings(old["said"][_point(s["pts"][n])], s["pts"][n]))}
        copies[i], brings[i] = set(said), said   # (#846) kept with what it says
        read_p = old["read_p"]() if s.get("txt") else set()
        points[i] = (here - copies[i]) | {n for n, p in enumerate(s.get("pts") or []) if n not in here and (i, 0, n) not in another and have_t
                                          and (_point(p) in have_t or _point_read(p) & read_t)}
        if i in olds:   # (#869) those saying something else of their range and flag than a copy here: sent again? (#877)
            # and those at the time of a result here with another value: the same record amended in value?
            amended = {n for n, p in enumerate(s.get("pts") or []) if n not in here and isinstance(p, list) and p and str(p[0]) in old["at"]}
            olds[i] = (olds[i], here | amended,
                       {n for n in here if old["all said"][_point(s["pts"][n])] != {crossmatch.said(s["pts"][n])}} | amended)
        txt[i] = {n for n, t in enumerate(s.get("txt") or []) if (i, 1, n) not in another and (_text(t) in have_t or _text(t) in have_p or _text_read(t) & read_p)}
        if not (s.get("pts") or s.get("txt")):
            empty.add(i)

    old_meta = _meta_lists(records.metas(db, pid))
    meta = {}
    for path, items in _meta_lists(data).items():
        have = {_entry(x) for x in old_meta.get(path) or []}
        meta[path] = {n for n, x in enumerate(items) if _entry(x) in have or _entry_before(x) in have}

    dups = {"events": dup, "points": points, "txt": txt, "series": empty, "meta": meta, "copies": copies, "brings": brings}
    if whole is None:   # (a pull places its rows itself)
        dups["placed"], dups["known"] = another, {}
        for eid, r in records_here:   # (#879: no lab event is kept for one)
            dups["known"].setdefault(eid, set()).add(r)
    _same_records(db, pid, data, dups, {i: o for i, o in olds.items() if isinstance(o, tuple) and o[1]}, whole, source)
    _settle(data, dups, set())
    dups["changed"] = _changed(db, pid, data, dups)
    return dups


def _repeated(data):
    """(#2041) {source key: [event id]} of the upload's events whose key more than one has, not all saying the same: an
    export's, two imports' records of one key (lab days and lab events apart, which have their own rule: #885, #887)."""
    by = collections.defaultdict(list)
    for e in data.get("events") or []:
        if isinstance(e, dict) and isinstance(e.get("key"), str) and e["key"].strip() and e.get("k") not in ("lab", "labitem"):
            by[e["key"]].append(e)
    many = {k: es for k, es in by.items() if len(es) > 1}
    if not many:
        return {}
    said = _sayings(data)
    return {k: [str(e["id"]) for e in es] for k, es in many.items() if len({said(e) for e in es}) > 1}


def _sayings(data):
    """What an event of the upload says, whole, to compare with one here: said(event)."""
    details = {str(k): d for k, d in (data.get("details") or {}).items()}
    costs = {}
    for c in data.get("costs") or []:
        if isinstance(c, dict) and c.get("id") is not None:
            costs.setdefault(str(c["id"]), c)
    return lambda e: _saying(e, details.get(str(e["id"])), costs.get(str(e["id"])))


def _saying(body, detail, cost):
    return _canon([_bare(body), _comparable(detail), {k: v for k, v in cost.items() if k != "id"} if isinstance(cost, dict) else cost])


def _others(db, pid, data, dup, hashes):
    """(#2041) Of the upload's events whose key a record here has (dup: {event id: key}), those that are another record
    of that key (_repeated) and say what none here does: added beside it. Which of them is the one here can't be told,
    so none is taken for its newer version either (_changed): nothing here is overwritten, nothing sent is left out."""
    many = {k: ids for k, ids in _repeated(data).items() if any(i in dup for i in ids)}
    if not many:
        return set()
    here = collections.defaultdict(set)
    for h in records._chunks(sorted({hashes[k] for k in many})):
        q = f"SELECT key_hash, body, detail, cost FROM events WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))})"
        for r in db.execute(q, (pid, *h)):
            here[r["key_hash"]].add(_saying(records._dec(r["body"]) or {}, records._dec(r["detail"]),
                                            records._dec(r["cost"]) if r["cost"] is not None else None))
    events, said = {str(e["id"]): e for e in data["events"] if isinstance(e, dict)}, _sayings(data)
    return {i for k, ids in many.items() for i in ids if said(events[i]) not in here[hashes[k]]}


def _coded_since(db, pid, fmt, fresh):
    """(#1337) {id(series): [series id]}: for each of an upload's series keyed by a LOINC code ("loinc:<code>") that no
    series here has, the series of the same importer saved under the same test (its name, or the name lab-aliases.json
    gives it) in the same unit, keyed otherwise. lab-aliases.json gave the test that code since: its importer keyed
    it by its name then, so a file imported before is found as here, not saved twice."""
    fresh = [s for s in fresh if str(s.get("key") or "").startswith("loinc:") and isinstance(s.get("name"), str)]
    if not fresh:
        return {}
    test = lambda name: " ".join(str(common.canonical_lab(name) or name or "").lower().split())   # noqa: E731
    saved = collections.defaultdict(list)
    for sid, b in records.series_of_format(db, pid, fmt):
        if not str(b.get("key") or "").startswith("loinc:"):
            for n in {x for x in (b.get("name"), b.get("reported")) if isinstance(x, str) and x}:
                saved[(test(n), common.unit_ident(b.get("unit")))].append(sid)
    return {id(s): sorted(set(found)) for s in fresh if (found := saved.get((test(s["name"]), common.unit_ident(s.get("unit")))))}


def _listed(s):
    """The listed lab that series s is of, by its name as its importer reported it (one matched to another test keeps it
    in "reported"), and the specimen that name tells it apart by: ("Glucose, Blood", "urine") of "Glucose (urine)", ""
    where it says none. A test's second unit is in its name too: "WBC (/hpf)", "Hemoglobin (urine) (g/dl)"."""
    name = s.get("reported") or s.get("name")
    names = (name, name.rsplit(" (", 1)[0]) if isinstance(name, str) else ()
    for n in names:
        if base := common.specimen_base(n):
            return base, n.rsplit(" (", 1)[1].rstrip(")")
    return next((lab for n in names if (lab := common.canonical_lab(n))), None), ""


def _told_apart_since(db, pid, fmt, labs, own):
    """{series index: {"lab", "specimen" (_listed's), "own": {series id}, "unit": {series id}, "all": {series id}}}: for
    the upload's series told apart from a listed lab by their specimen ("Glucose (urine)", common.series_name), and
    those of that lab itself, what their importer saved. A file imported before results were told apart has its urine
    results in the lab's own series here, its blood test's too, and the keys and names of both may differ since.
      own   its own series, by its key (own: {series index: [series id]}) or, without one, its name and unit
      unit  the lab's other series in its unit: one that says no specimen (it may hold both) or says the same one
      all   those in any unit: where its text results are looked for ("3+" has none)
    A result in one of the others only may be this one, or another specimen's of that time and value (_anothers)."""
    of = {i: _listed(s) for i, s in enumerate(labs) if isinstance(s, dict)}
    apart = {lab for lab, specimen in of.values() if specimen}
    if not apart:
        return {}
    saved, named = collections.defaultdict(list), collections.defaultdict(set)
    for sid, b in records.series_of_format(db, pid, fmt):
        lab, specimen = _listed(b)
        saved[lab].append((sid, specimen, common.unit_ident(b.get("unit"))))
        if not b.get("key"):
            named[(str(b.get("name")), str(b.get("unit")))].add(sid)
    out = {}
    for i, (lab, specimen) in of.items():
        if lab in apart:
            s = labs[i]
            mine = set(own[i]) if i in own else named[(str(s.get("name")), str(s.get("unit")))]
            unit_here = common.unit_ident(s.get("unit"))
            others = [(sid, unit) for sid, said, unit in saved[lab] if sid not in mine and said in ("", specimen)]
            out[i] = {"lab": lab, "specimen": specimen, "own": mine, "all": {sid for sid, _ in others},
                      "unit": {sid for sid, unit in others if unit == unit_here or not unit or not unit_here}}
    return out


def _results_of(db, pid, series_ids, sent):
    """{series id: (its import, its results, its text results)} of these series here, those at a time one of the series
    sent has a result: one here is compared with one sent at its own time only."""
    times = {str(x[0]) for s in sent for field in ("pts", "txt") for x in s.get(field) or [] if isinstance(x, list) and x}

    def asked(results):
        return [x for x in results if not (isinstance(x, list) and x) or str(x[0]) in times]
    out = {sid: (imp, [], asked(txt)) for sid, imp, txt in records.series_texts(db, pid, series_ids)}
    by = collections.defaultdict(list)
    for _, sid, _, _, p in records.series_results(db, pid, series_ids) if times else ():
        by[sid].append(p)
    for sid, pts in by.items():
        out[sid][1].extend(asked(pts))
    return out


def _finder(pts, txt):
    """A function saying whether a result sent (text: a text result) is at the time and of the value of one of these
    results here, as find() compares them."""
    said = {*map(_point, pts), *map(_text, txt)}
    texts = set().union(*map(_text_read, txt))
    numbers = functools.cache(lambda: set().union(*map(_point_read, pts)))   # (read only where a text result asks)

    def has(x, text):
        if text:
            return _text(x) in said or bool(_text_read(x) & numbers())
        return _point(x) in said or bool(_point_read(x) & texts)
    return has


def _anothers(db, pid, data, src, moved, here):
    """The upload's results that a series here has at their time and value, but that are another specimen's: a new urine
    glucose of 100 mg/dL where the blood test's was 100 too. Their own row tells: a result saved from this file, or from
    another of its source, has its row here (_rows_here).
      - One that only a series other than its own (_told_apart_since's "unit", "all") has is here if its row is. One whose
        row isn't can't be told from a new one, so it's added: a copy can be seen and removed, a result left out can't.
      - One of the blood test that its own series has is here, as any result's copy is; but where what that series has is
        only the urine result this upload has too (saved there before), and its own row isn't here, it's another.
    src: the records the upload's rows are in. here: _results_of the series asked about. -> ({(series index, whether a
    text result, its index): its row in the upload or None} of those that are another, {(event id, row index)} of the
    others' rows that are records of their own here)."""
    labs, asked, sure = data["labs"], [], []   # [(series index, whether a text result, its index)]
    for i, m in moved.items():
        in_own = _finder(*_put_together(here, m["own"], m["own"]))
        in_others = _finder(*_put_together(here, m["unit"], m["all"]))
        for text, field in enumerate(("pts", "txt")):
            for n, x in enumerate(labs[i].get(field) or []):
                if not isinstance(x, list) or len(x) < 2:
                    continue
                if in_own(x, text):
                    if not m["specimen"]:
                        sure.append((i, text, n))
                elif in_others(x, text):
                    asked.append((i, text, n))
    if not asked:
        return {}, set()

    def result(x):
        return labs[x[0]]["txt" if x[1] else "pts"][x[2]]

    def said(x):
        return moved[x[0]]["lab"], (_text if x[1] else _point)(result(x))
    urine = {said(x) for x in asked if moved[x[0]]["specimen"]}
    sure = [x for x in sure if said(x) in urine]
    rows = _rows_by_value(src, [labs[i] for i in moved])
    of = {x: _rows_like(rows, moved[x[0]]["lab"], moved[x[0]]["specimen"], result(x)) for x in asked + sure}
    kept, by_record = _rows_here(db, pid, src, {r for rs in of.values() for r in rs}, {here[sid][0] for m in moved.values() for sid in m["own"] | m["all"]})
    alike, taken = collections.defaultdict(list), collections.Counter(of[x] for x in sure)   # the results the same rows may be
    for x in asked:
        alike[of[x]].append(x)
    new = set()
    for rs, xs in alike.items():   # as many are here as of the rows; where those are fewer and nothing tells whose they are, none is
        room = max(len(kept.intersection(rs)) - taken[rs], 0)
        if room < len(xs):
            new.update(xs[room:] if len({x[0] for x in xs}) == 1 else xs)
    urine = collections.Counter(said(x) for x in asked if moved[x[0]]["specimen"] and x not in new)

    @functools.cache
    def in_own_series(i):   # how many of each result its own series has here
        pts, txt = _put_together(here, moved[i]["own"], moved[i]["own"])
        return collections.Counter([*map(_point, pts), *map(_text, txt)])
    for x in sure:
        if urine[said(x)] and not kept.intersection(of[x]) and in_own_series(x[0])[said(x)[1]] <= urine[said(x)]:
            new.add(x)
    placed, given, left = {}, set(kept), {}   # left: the rows alike not yet looked at
    for x in sorted(new):   # its row: one of those alike that isn't here, each once
        placed[x] = next((r for r in left.setdefault(of[x], iter(of[x])) if r not in given), None)
        given.add(placed[x])
    return placed, {r for x in asked if x not in placed for r in by_record.intersection(of[x])}


def _put_together(here, with_pts, with_txt):
    """The results of the series with_pts and the text results of the series with_txt, of here (_results_of)."""
    return [p for sid in sorted(with_pts) for p in here[sid][1]], [t for sid in sorted(with_txt) for t in here[sid][2]]


def _row_says(row):
    """What a drawer row says, to find it by: (its test, its value), a listed test's by its listed name, a number by
    its size ("5" and "5.0")."""
    name = " ".join(str(row[0] or "").split())
    return common.canonical_lab(name) or name.lower(), crossmatch._value([None, None, None, None, None, row[1]]) or str(row[1]).strip()


def _result_rows(events):
    """The drawer rows of these events' results ([(event, its details)]): (event, details, row index, what it says)."""
    for e, d in events:
        if isinstance(d, dict) and d.get("type") == "result" and isinstance(d.get("rows"), list):   # (an uploaded data.json's may be anything)
            for r, row in enumerate(d["rows"]):
                if isinstance(row, list) and len(row) > 1:
                    yield e, d, r, _row_says(row)


def _rows_by_value(src, series):
    """The upload's result rows by what they say: {(day or None for any, test, specimen, value): [(event id, row index)]}.
    The specimen as told apart: where each row has its record (a FHIR file's), by the one of these series it's of
    (common.RECORDS), else by its event's words for its panel and specimen; "" where they don't say."""
    records_of = {k: _listed(s)[1] for s in series if isinstance(s.get(common.RECORDS), list) for k in s[common.RECORDS] if isinstance(k, str)}
    details, out = {str(k): d for k, d in (src.get("details") or {}).items()}, collections.defaultdict(list)
    for e, d, r, (test, value) in _result_rows((e, details.get(str(e.get("id")))) for e in src.get("events") or [] if isinstance(e, dict)):
        specimen = records_of.get(_row_record(e, d, r)[1], "") if isinstance(d.get("keys"), list) else common.specimen_said(d["rows"][r][0], d.get("order"), d.get("name"), specimen=d.get("specimen"))
        for day in (crossmatch._day(e.get("t")), None):
            out[(day, test, specimen, value)].append((str(e["id"]), r))
    return out


def _rows_like(rows, lab, specimen, x):
    """The rows (_rows_by_value) that may show result x of a listed lab: of its specimen, else those saying none; of its
    day, else (a report dated otherwise than its result) of any."""
    says = [v for v in (crossmatch._value(x if len(x) > 2 else [None, None, None, None, None, x[1]]), crossmatch._shown(x).strip()) if v]
    for day in (crossmatch._day(x[0]), None):
        for of in dict.fromkeys((specimen, "")):
            for value in says:
                if found := rows.get((day, lab, of, value)):
                    return tuple(found)
    return ()


def _id_alone(own):
    """A FHIR record's key without its server, which the importer names only in an upload of two servers' records: a file
    of one saved before, then one of both, hold the same results (of one time and value too, as _rows_here asks)."""
    return own and re.sub(r"^fhir:.*\|(?=[A-Za-z]+/[^|/?]+$)", "fhir:", own)


def _rows_here(db, pid, src, asked, imports):
    """Which of these rows of the upload (asked: {(event id, row index)}) are rows here, saying the same: all, and those
    found by their own record (an Observation's id). The others are by their event's key, as many as that event has here. A
    record that isn't in the event of that key is looked for in the lab events of imports (#879: it came in a report, or
    by itself)."""
    events = {str(e["id"]): e for e in src.get("events") or [] if isinstance(e, dict) and "id" in e}
    details = {str(k): d for k, d in (src.get("details") or {}).items()}
    sent = {}   # {row: (its event's key, its own record's or None, what it says)}
    for eid, r in asked:
        key, own = _row_record(events[eid], details[eid], r)
        sent[(eid, r)] = key, _id_alone(own), _row_says(details[eid]["rows"][r])
    records_here, unnamed = set(), collections.Counter()

    def read(found):
        for e in found:
            of_event = collections.Counter()
            for _, d, r, says in _result_rows([(e, e["detail"])]):
                key, own = _row_record(e, d, r)
                if own:
                    records_here.add((_id_alone(own), says))
                else:
                    of_event[(key, says)] += 1
            unnamed.update({k: n - unnamed[k] for k, n in of_event.items() if n > unnamed[k]})   # (the most one event has)
    read(records.events_with_keys(db, pid, {key for key, _, _ in sent.values() if isinstance(key, str) and key.strip()}))
    if any(own and (own, says) not in records_here and not unnamed[(key, says)] for key, own, says in sent.values()):
        read(records.labitems_of(db, pid, imports))
    by_record = {row for row, (_, own, says) in sent.items() if own and (own, says) in records_here}
    out = set(by_record)
    for row, (key, _, says) in sorted(sent.items()):
        if row not in out and unnamed[(key, says)] > 0:
            unnamed[(key, says)] -= 1
            out.add(row)
    return out, by_record


def _comparable(d):
    """A record's details as compared for a change (#920): not where its file is kept, nor a lab day's list."""
    return {k: v for k, v in d.items() if k not in ("url", "ids")} if isinstance(d, dict) else d


VER = records.VER   # (#955) which version of its record an event or a list's entry is: {"server", "at", "of"}
EMPTY = (None, "", [], {})
FLAGS = ("abn", "hidden")   # an event's marks whose absence says no (a claim no longer denied), not a field left out
PLAIN_FHIR = re.compile(r"fhir:[A-Za-z]+/[^|?#]+$")   # a FHIR resource's plain id: one server's, not every server's
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _bare(body):
    """An event's body or a list's entry as compared for a change: not its id, import or version (#955)."""
    return {k: v for k, v in body.items() if k not in ("id", "imp", VER)} if isinstance(body, dict) else body


def _kept(here, sent, flags=()):
    """(#955) What its source sends of a record now, with what's here of each field it leaves out or sends empty: a
    smaller export of the same portal (a visit without the Practitioner and Location it names) wiped a visit's who,
    where and diagnosis to "". flags: fields whose absence says no, taken as sent."""
    if not isinstance(sent, dict):
        return here if sent in EMPTY else sent
    out = dict(sent)
    for k, v in (here.items() if isinstance(here, dict) else ()):
        if k not in flags and out.get(k) in EMPTY and v not in EMPTY:
            out[k] = v
    return out


def _amounts(here, sent, was):
    """What's here with each amount that is still as it was read before (was: REREAD's {field: amount}) as sent has it
    now, a claim's lines' too. One that isn't (a voided claim's $0, one corrected already) stays."""
    if not isinstance(here, dict) or not isinstance(sent, dict) or not isinstance(was, dict):
        return here
    out = {**here, **{f: sent[f] for f, x in was.items() if f in sent and f in here and here[f] == x}}
    a, b = here.get("lines"), sent.get("lines")
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out["lines"] = [_amounts(x, y, was) for x, y in zip(a, b)]
    return out


def _server(x):
    return str(x or "").strip().rstrip("/").lower()


def _said_source(x):
    """(#967) Where a record of an upload (an event's body, a list's entry) says it came from, as given: its VER's server
    (the FHIR importer's: its server's base), else its source (#968: a C-CDA's custodian, a CareSpace export's clinic).
    "" where it doesn't say. A server only by its stable part (#1022: one saved before saying a meta.source stamped
    per write, "#<request id>", says none)."""
    v = x.get(VER) if isinstance(x, dict) and isinstance(x.get(VER), dict) else {}
    return str(common.stable_source(v.get("server")) or v.get("source") or "").strip()


def _source(x, base=None):
    """(#967) The same of a record here, as compared (_server), else the server of the connection whose pull saved it
    (base); "" where neither says."""
    return _server(_said_source(x) or base)


def _plain(key):
    """(#967) Whether a source key names its record by an id that another source's record can have too, and doesn't
    say the source: a FHIR resource's plain id (fhir:<type>/<id>), a C-CDA entry's (ccda:<root>^<extension>), a
    CareSpace document's file name (#968). Any record key (_record_key) whose part after the importer's name says no
    source ("|"); only a record that says its source (_said_source) is keyed by it."""
    return _record_key(key) and "|" not in key.split(":", 1)[-1]


def _named(key, source):
    """(#967) A plain key naming its source: "<importer>:<source>|<rest>" (fhir:<server>|<type>/<id>, as the FHIR
    importer keys the resources of an upload that mixes servers)."""
    prefix, rest = key.split(":", 1)
    return f"{prefix}:{source}|{rest}"


def _own_keys(db, pid, data, also=None):
    """(#967) A record of the upload whose plain key (_plain) another source's record holds here is a record of its own,
    not that one: its key is made to name its source (_named), in place, before find() looks for duplicates by key.
    So clinic B's medication with hospital A's ids is added beside hospital A's (it was left out as a duplicate, and
    #920 put it in hospital A's place before #955), and clinic B's file sent again finds its own by that key. A record
    here under its key naming its source is its own already; one under the plain key from the same source, or from one
    it doesn't say (a record saved before #955), is the same record, as before. Events (not lab days nor lab events,
    whose results have their own rule: #869, #885) and the profile-wide lists' entries. A pull's (#971: sync._save)
    are keyed so too, in the whole set it has read and in what it read now alike (named()); also: the server of its
    connection, which a record here saying no source of its own, saved by a connection to it, is from (#1021: where the
    server sends a stable meta.source, its records say that, and its records saved before #955 none, so its own were
    taken for another source's). -> {(its list's path or None, the plain key): the key naming its source} of those
    keyed so."""
    cands, out = [], {}   # (the record, its plain key, its source as given, its list's path or None)
    for e in data.get("events") or []:
        if isinstance(e, dict) and e.get("k") not in ("lab", "labitem") and _plain(e.get("key")) and (s := _said_source(e)):
            cands.append((e, e["key"], s, None))
    for path, items in _meta_lists(data).items():
        for x in items:
            if isinstance(x, dict) and _plain(x.get("key")) and (s := _said_source(x)):
                cands.append((x, x["key"], s, path))
    if not cands:
        return out
    bases = {r[0]: r[1] for r in db.execute("""SELECT i.id, c.fhir_base FROM imports i JOIN connections c ON c.id = i.connection_id
                                               WHERE i.profile_id=?""", (pid,))}   # (a connection's records: its server)
    held = collections.defaultdict(list)   # (list path or None, key) -> [the source of each record here under it]
    wanted = {k for _, key, s, _ in cands for k in (key, _named(key, s))}
    if any(path is None for *_, path in cands):
        hashes = records.key_hashes(db, wanted)
        by_hash = {h: k for k, h in hashes.items()}
        for h in records._chunks(sorted(set(hashes.values()))):
            q = f"SELECT import_id, key_hash, body FROM events WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))})"
            for r in db.execute(q, (pid, *h)):
                held[(None, by_hash[r["key_hash"]])].append(_source(records.body_of(r["body"]), bases.get(r["import_id"])))
    if any(path is not None for *_, path in cands):
        for r in db.execute("SELECT id, meta FROM imports WHERE profile_id=?", (pid,)):
            for path, items in _meta_lists(records.meta_of(r["meta"])).items():
                for x in items:
                    if isinstance(x, dict) and x.get("key") in wanted:
                        held[(path, x["key"])].append(_source(x, bases.get(r["id"])))
    for x, key, s, path in cands:
        own, plain = held.get((path, _named(key, s))), held.get((path, key))
        if own or plain and all(h and h not in (_server(s), _server(also)) for h in plain):
            x["key"] = out[(path, key)] = _named(key, s)
    return out


def named(data, keys):
    """(#971) _own_keys' keys given to the same records in another set of them (a pull's, read now, beside the whole
    set read so far): keys, {(list path or None, plain key): key naming its source}."""
    for e in data.get("events") or []:
        if isinstance(e, dict) and e.get("k") not in ("lab", "labitem") and (None, e.get("key")) in keys:
            e["key"] = keys[(None, e["key"])]
    for path, items in _meta_lists(data).items():
        for x in items:
            if isinstance(x, dict) and (path, x.get("key")) in keys:
                x["key"] = keys[(path, x["key"])]


def _same_source(key, sent, here, base=None, sent_d=None, here_d=None, saved=None):
    """(#955) Whether a record here and the upload's under its key are one record of one source: a FHIR resource's
    plain id ("fhir:<type>/<id>", which another portal's resource can have too) on the same server (its VER's, else the
    server of the connection that pulled the one here: base), never where one's is unknown; where neither's is known (an
    iPhone's Health Records name none), only with the same name and date too (_alike) and from what is known to be
    newer (_tells; saved: when the one here was); a claim of the same insurer. Two portals' exports with the same plain
    ids put clinic B's medication and problem in place of hospital A's. (#968) Any other record whose VER says its source both here and in the upload (a C-CDA's custodian, a
    CareSpace export's clinic), the same one; where either doesn't, its importer (the key's prefix), as before."""
    if PLAIN_FHIR.match(str(key).split("#", 1)[0]):
        srv = lambda x: common.stable_source((x.get(VER) or {}).get("server"))   # (#1022) its stable part
        a, b = _server(srv(sent)), _server(srv(here) or base)
        if a != b or not a and not (_alike(sent, here) and _tells(sent, here, saved)):
            return False
    elif (a := _source(sent)) and (b := _source(here)) and a != b:
        return False
    if isinstance(sent_d, dict) and isinstance(here_d, dict) and sent_d.get("insurer") and here_d.get("insurer"):
        return str(sent_d["insurer"]).strip().lower() == str(here_d["insurer"]).strip().lower()
    return True


def _alike(sent, here):
    """Whether two records under one plain id have the same name and date, so they can be one record where neither says
    its server: a stopped medicine, a resolved problem."""
    name = lambda x: " ".join(str(x.get("title") or x.get("name") or "").lower().split())   # noqa: E731
    return bool(name(sent)) and (name(sent), sent.get("t") or sent.get("date")) == (name(here), here.get("t") or here.get("date"))


def _before(a, b):
    """Whether time a is before time b (ISO, a date or an instant: by the day where either is a date)."""
    a, b = str(a), str(b)
    if len(a) > 10 and len(b) > 10:
        try:
            x, y = (datetime.fromisoformat(v.replace("Z", "+00:00")) for v in (a, b))
            return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)) < (y if y.tzinfo else y.replace(tzinfo=timezone.utc))
        except ValueError:
            pass
    return a[:10] < b[:10]


def _older(sent, here):
    """(#955) Whether the upload's version of a record is older than the one here: by their lastUpdated where both
    say it (VER "at"), else by the dates of the uploads they came in ("of": what the upload says of its own date, a
    FHIR bundle's timestamp, else the latest date it holds, _own_date). November's export, then March's, put back the
    medication stopped since and the problem resolved since. Where neither tells, not older."""
    return _age(sent.get(VER) or {}, here.get(VER) or {}) == "older"


def _age(a, b):
    """Whether version a is "older" or "newer" than version b (each a VER's "at" and "of"), or None: it can't be told."""
    for f in ("at", "of"):
        if a.get(f) and b.get(f):
            return "older" if _before(a[f], b[f]) else "newer" if _before(b[f], a[f]) else None
    return None


def _row_age(a, b):
    """_age of two results' versions: when each was last changed, or, where one doesn't say, when its upload says it was
    made. None too where the uploads' own dates say it's the other way round."""
    x, y = a.get("at") or a.get("of"), b.get("at") or b.get("of")
    age = _age({"at": x}, {"at": y})
    if bool(a.get("at")) != bool(b.get("at")) and (made := _age({"of": a.get("of")}, {"of": b.get("of")})) and made != age:
        return None
    return age


def _row_ver(body, own, r):
    """The version of row r of a lab event (its body): the row's own record's (own, its key; else by its place) in VER's
    "rows", with the date its upload says it was made (the row's own, "" for none, where a later upload updated it). Only what a source states: not a date alone, the latest an upload
    holds (_own_date), which says what it covers (one visit's file, downloaded after a full export, isn't the older)."""
    v = body.get(VER) if isinstance(body, dict) and isinstance(body.get(VER), dict) else {}
    mine = (v.get("rows") or {}).get(own or f"#{r}") if isinstance(v.get("rows"), dict) else None
    v = {"of": v.get("of"), **(mine if isinstance(mine, dict) else {})}
    return {k: v[k] for k in ("at", "of") if isinstance(v.get(k), str) and (k == "at" or len(v[k]) > len("2026-01-01"))}


def _own_date(data):
    """(#955) An upload's own date where it doesn't say one: the latest date it holds (its events' and results'), as
    an export made later holds later records. None where it holds none."""
    days = [str(x)[:10] for e in data.get("events") or [] if isinstance(e, dict) for x in (e.get("t"), e.get("end")) if x]
    days += [str(p[0])[:10] for s in data.get("labs") or [] if isinstance(s, dict) for p in s.get("pts") or [] if isinstance(p, list) and p and p[0]]
    days = [d for d in days if DAY.match(d)]
    return max(days) if days else None


def _same_words(x):
    return " ".join(str(x or "").split()).casefold()


def withdrawn(db, pid, gone):
    """The review's note on the records here that the upload says were entered in error, cancelled or withdrawn (gone:
    [{"key", "server", "at", "what": [its names]}] of an importer; from a child, so anything else is dropped), or None.
    They're named, never taken out: a file can't delete. Not one a newer version than the upload's put here, nor another
    source's, nor, where a server isn't known for both, another thing's than it says (two hospitals' records can have
    one id). One with no name here isn't in it."""
    vers = collections.defaultdict(list)
    for g in gone if isinstance(gone, list) else []:
        if isinstance(g, dict) and isinstance(g.get("key"), str) and _record_key(g["key"]):
            v = {k: g[k] for k in ("server", "at") if isinstance(g.get(k), str)}
            v["what"] = {_same_words(x) for x in (g["what"] if isinstance(g.get("what"), list) else []) if isinstance(x, str)}
            vers[g["key"]].append(v)
            if v.get("server") and _plain(g["key"]):
                vers[_named(g["key"], common.stable_source(v["server"]))].append(v)
    if not vers:
        return None
    bases = {r[0]: r[1] for r in db.execute("""SELECT i.id, c.fhir_base FROM imports i LEFT JOIN connections c ON c.id = i.connection_id
                                               WHERE i.profile_id=?""", (pid,))}
    found = []   # (its day, what it is)

    def met(key, x, imp, here, t, what, *names):
        b = _source(x, bases.get(imp))
        for v in vers[key]:
            a = _source({VER: v})
            if what.strip() and not (a and b and a != b) and _age(v, here) != "older" and \
                    (a and b or v["what"] & {_same_words(y) for y in names}):
                found.append((str(t or "")[:10], what))
    hashes = records.key_hashes(db, vers)
    for h in records._chunks(sorted(set(hashes.values()))):
        for r in db.execute(f"SELECT import_id, body FROM events WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))})", (pid, *h)):
            x = records._dec(r["body"]) or {}
            if x.get("key") in vers and x.get("k") not in ("lab", "labitem"):
                met(x["key"], x, r["import_id"], x.get(VER) or {}, x.get("t"), *[str(x.get("title") or "")] * 2)
    if any("/" in k for k in vers):   # a result is found by its row's own record
        for e in records.labitems_of(db, pid, set(bases)):
            d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
            for n, k in enumerate(d.get("keys") or []):
                if k in vers and n < len(d.get("rows") or []):
                    met(k, e, e.get("imp"), _row_ver(e, k, n), e.get("t"), " ".join(str(x) for x in d["rows"][n][:3] if x),
                        *d["rows"][n][:1])
    for r in db.execute("SELECT id, meta FROM imports WHERE profile_id=?", (pid,)):
        for items in _meta_lists(records.meta_of(r["meta"])).values():
            for x in items:
                if isinstance(x, dict) and isinstance(x.get("key"), str) and x["key"] in vers:
                    kin = x.get("relation")   # (a relative's family history, by who it is)
                    met(x["key"], x, r["id"], x.get(VER) or {}, x.get("date") or x.get("t"),
                        f"Family history: {kin}" if kin else str(x.get("name") or x.get("title") or ""),
                        x.get("name"), x.get("title"), x.get("substance"), kin)
    found = sorted(set(found))
    if not found:
        return None
    n = len(found)
    return (f"{n} record{'s' if n != 1 else ''} already here {'are' if n != 1 else 'is'} marked as cancelled, withdrawn or entered in "
            "error in this upload: " + "; ".join(what + (f" ({t})" if t else "") for t, what in found[:10]) + (f" and {n - 10} more" if n > 10 else "")
            + f". Adding it leaves {'them' if n != 1 else 'it'} here as {'they are' if n != 1 else 'it is'}.")


def _versioned(x, own):
    """A record of the upload (an event's body, a list's entry) with its VER's "of", the upload's own date, where its
    importer gave none (_own_date): so a later upload can tell whether it's older (_older)."""
    v = x.get(VER) if isinstance(x.get(VER), dict) else {}
    return {**x, VER: {**v, "of": own}} if own and not v.get("of") else x


def _tells(sent, here, saved):
    """Whether the upload's version of a record that no server names is known to be the newer: by their lastUpdated, or
    by the dates of what they came in (VER "of") where both are of one kind, an export's own time (dated()) or the
    latest day it held; else an export made after the import that saved the record here (saved: its time). A record
    saved before an export's own time was kept has only the latest day it held, which an older export's own time can
    follow: where it can't be told, the record here stays as it is, never Stopped or Resolved back to Active."""
    a, b = sent.get(VER) or {}, here.get(VER) or {}
    if a.get("at") and b.get("at"):
        return _before(b["at"], a["at"])
    x, y = str(a.get("of") or ""), str(b.get("of") or "")
    if x and y and (len(x) > 10) == (len(y) > 10):
        return _before(y, x)
    return len(x) > 10 and bool(saved) and _before(datetime.fromtimestamp(saved, timezone.utc).isoformat(), x)


def dated(data, day):
    """The records of an upload that says when it was made (an Apple Health export's ExportDate) say so (VER "of"), in
    place: two exports whose latest record is the same are told apart (_older). Where day is None, as they were."""
    mine = lambda x: isinstance(x, dict) and _record_key(x.get("key")) and x.get("k") not in ("lab", "labitem")   # noqa: E731
    for items in [data.get("events") or [], *_meta_lists(data).values()]:
        items[:] = [_versioned(x, day) if mine(x) else x for x in items]


def _said(v):
    """A field's value as the review says it: text as it is, a number without a trailing .0, a list of words joined."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (int, float, str)):
        return str(v)[:120]
    if isinstance(v, list) and all(isinstance(y, (str, int, float)) for y in v):
        return ", ".join(map(str, v))[:120]
    return "…"


def _what(pairs):
    """(#955) What a change changes, for the review: [[field, before, after]] of each field that differs, its details'
    first, then the event's own, then its Costs row's (never its key, version, file or list of lab events; its subtitle
    only where nothing else differs, as it's made of the rest). pairs: [(here, as it'd be)]."""
    out, sub = [], None
    for old, new in pairs:
        old, new = old if isinstance(old, dict) else {}, new if isinstance(new, dict) else {}
        for k in list(new) + [k for k in old if k not in new]:
            if k in ("id", "imp", "key", VER, "url", "ids", "src", "seq") or _canon(old.get(k)) == _canon(new.get(k)):
                continue
            w = [k, _said(old.get(k)), _said(new.get(k))]
            if k == "sub":
                sub = w
            elif w not in out:
                out.append(w)
    return (out or ([sub] if sub else []))[:8]


def _changed(db, pid, data, dups):
    """(#920) The upload's records already here (by their source key: find()'s duplicates) that their source sends again
    saying something else: {"events": {event id}, "meta": {path: {index}}, "rows": {event id: [(the record here's id,
    its body, details and Costs row as they'd be, what changes)]}, "entries": {(path, index): (the import whose entry
    it is, its key, the entry as it'd be, what changes)}}. An event whose key names its record (_record_key: never a
    day's, nor a hash of its content, which a change makes another), not a lab day's or a lab event's (their results
    and rows have their own rule, #869), whose body, details or Costs row differ from the one here; an entry of the
    profile-wide lists (the problem list, upcoming visits) with another one under its key.

    (#955) Only from the same source (_same_source: a FHIR resource's plain id on the same server, never another
    portal's with the same id), never from an older version (_older), and never emptying a field the upload leaves out
    or sends empty (_kept): what it would be, kept from what's here, is what's compared with what's here. Each says
    what it changes (_what), for the review to name, with a tick to leave it out (keep(): its "x:" ref).

    One whose key is a hash that holds an amount as it was read before (REREAD) has only such amounts corrected
    (_amounts), as nothing tells whether the file is the older one: the rest stays as it is here."""
    events = {str(e["id"]): e for e in data.get("events") or [] if isinstance(e, dict) and "id" in e}
    details = {str(k): d for k, d in (data.get("details") or {}).items()}
    costs = {str(c["id"]): c for c in data.get("costs") or [] if isinstance(c, dict) and c.get("id") is not None}
    own = _own_date(data)
    ours = lambda x: _record_key(x.get("key")) or isinstance(x.get(REREAD), dict) and isinstance(x.get("key"), str)   # noqa: E731
    keyed = {i: events[i]["key"] for i in dups["events"] if i in events and ours(events[i])
             and events[i].get("k") not in ("lab", "labitem")}
    apart, first = {i for ids in _repeated(data).values() for i in ids}, {}
    for i, k in keyed.items():   # (#2041) of one key: said apart, each here already as it is (_others); the same, once
        first.setdefault(k, i)
    keyed = {i: k for i, k in keyed.items() if i not in apart and first[k] == i}
    bases = {r[0]: r[1] for r in db.execute("""SELECT i.id, c.fhir_base FROM imports i JOIN connections c ON c.id = i.connection_id
                                               WHERE i.profile_id=?""", (pid,))}   # (a connection's records: its server)
    made = dict(db.execute("SELECT id, at FROM imports WHERE profile_id=?", (pid,)).fetchall())   # when each was saved
    hashes = records.key_hashes(db, keyed.values())
    here = collections.defaultdict(list)
    for h in records._chunks(sorted(set(hashes.values()))):
        q = f"SELECT id, import_id, key_hash, body, detail, cost FROM events WHERE profile_id=? AND key_hash IN ({','.join('?' * len(h))})"
        for r in db.execute(q, (pid, *h)):
            here[r["key_hash"]].append(r)
    out, rows = set(), {}
    for i, k in keyed.items():
        was = events[i].get(REREAD)
        body = _versioned({x: v for x, v in events[i].items() if x not in ("id", "imp", REREAD)}, own)
        for r in here.get(hashes[k]) or []:
            old_b, old_d = records.body_of(r["body"]), records.detail_of(r["detail"])
            old_c = records._dec(r["cost"]) if r["cost"] is not None else None
            if not _same_source(k, body, old_b, bases.get(r["import_id"]), details.get(i), old_d, made.get(r["import_id"])) or was is None and _older(body, old_b):
                continue
            if was is not None:
                if stage(str((old_c or old_d or {}).get("status") or "")) == 2:   # voided here: its amounts count for nothing, never raised
                    continue
                b, d, c = old_b, _amounts(old_d, details.get(i), was), _amounts(old_c, costs.get(i), was)
            else:
                b, d = _kept(old_b, body, FLAGS), _kept(old_d, details.get(i))
                c = _kept(old_c, {**costs[i], "id": r["id"]}) if i in costs else old_c   # a Costs row the new one lacks stays
            if (_canon(_bare(old_b)), _canon(_comparable(old_d)), _canon(old_c)) != (_canon(_bare(b)), _canon(_comparable(d)), _canon(c)):
                out.add(i)
                rows.setdefault(i, []).append((r["id"], b, d, c, _what([(_comparable(old_d), _comparable(d)), (old_b, b), (old_c, c)])))
    lists = _meta_lists(data)
    reread = {(path, k) for path, items in lists.items() for x in items if isinstance(x, dict) and isinstance(x.get(REREAD), dict) for k in (x.get("key"), x.get(BEFORE)) if isinstance(k, str) and k.strip()}
    have = collections.defaultdict(list)   # (path, key) -> [(import id, its entry, its connection's server)], the latest first
    for r in db.execute("SELECT id, meta FROM imports WHERE profile_id=? ORDER BY id DESC", (pid,)):
        for path, items in _meta_lists(records.meta_of(r["meta"])).items():
            for x in items:
                if isinstance(x, dict) and isinstance(x.get("key"), str) and (_record_key(x["key"]) or (path, x["key"]) in reread):
                    have[(path, x["key"])].append((r["id"], x, bases.get(r["id"])))
    meta, entries = {}, {}
    for path, items in lists.items():
        for n in sorted(dups["meta"].get(path, ())):
            x = items[n] if n < len(items) and isinstance(items[n], dict) else None
            if x is None:
                continue
            was, sent = x.get(REREAD), _versioned(x, own)
            for target, old, base in [y for k in (x.get("key"), was is not None and x.get(BEFORE)) if isinstance(k, str) for y in have.get((path, k)) or []]:
                if not _same_source(x["key"], sent, old, base, saved=made.get(target)) or was is None and _older(sent, old):
                    continue
                # (#2140) an allergy that says none is known is listed for these: what a file known to be newer no longer sends of them goes
                gone = ("note", "reactions", "severity", "criticality") if x.get("type") == "Allergy" and common.says_none_known(x) and common.says_none_known(old) \
                    and _age(sent.get(VER) or {}, old.get(VER) or {}) == "newer" else ()
                now = _kept(old, sent, gone) if was is None else _amounts(old, sent, was)
                if _canon(_bare(old)) != _canon(_bare(now)):
                    meta.setdefault(path, set()).add(n)
                    entries[(path, n)] = (target, old["key"], now, _what([(old, now)]))
                break   # (the latest of its source's)
    return {"events": out, "meta": meta, "rows": rows, "entries": entries}


# a source key scoped to a day (docs/importers.md, "Source keys": "<NAME>:labitem:<YYYY-MM-DD>", with "|<org>" or a
# panel after it, and "<NAME>:labday:<YYYY-MM-DD>"), not one record's: every source's results of that day have it (#885)
DAY_KEY = re.compile(r"[^:|]+:lab(?:item|day):\d{4}-\d{2}-\d{2}(?:\||$)")


def day_key(key):
    """Whether a source key is scoped to a day (DAY_KEY): a FHIR file's results on their own, a CareSpace day's panel."""
    return isinstance(key, str) and bool(DAY_KEY.match(key))


def _record_key(key):
    """Whether a source key names one record of its source (a report's id, a document's, an Observation's:
    docs/importers.md, "Source keys"): never a hash of the result's content (":h:"), which every copy of it has (#869),
    nor a key scoped to a day (day_key), which another source's results of that day have too (#885)."""
    return isinstance(key, str) and bool(key.strip()) and ":h:" not in key and not day_key(key)


def _row_record(event, detail, r):
    """(#885) Row r of a labitem as the record it is: (the labitem's key, the row's own record's key or None). A row's
    own is in its details' "keys" (the FHIR importer's: each row's Observation, its labitem a day's or a report's)."""
    own = detail.get("keys") if isinstance(detail, dict) else None
    own = own[r] if isinstance(own, list) and r < len(own) and _record_key(own[r]) else None
    return (event or {}).get("key"), own


def _same_record(a, b):
    """(#885) Whether two rows (_row_record) are one record of one source: each with its own record's key, the same
    one; else the same labitem key where it names one record (a report's; a row kept before rows had keys of their
    own). Never by a key scoped to a day, which another source's copy of a result at that time has too: a hospital's
    Potassium (3.5–5.1, High), then a health plan's, another Observation with no range, was taken for the hospital's
    amended and wiped out its range and flag."""
    if a[1] and b[1]:
        return a[1] == b[1]
    return _record_key(a[0]) and a[0] == b[0]


def _same_lab_source(sent, here, base=None, also=None):
    """(#970) Whether a lab event of the upload and one here can hold one record of one source: not where both say their
    source (their VER's server or source: a FHIR file's server, a C-CDA's custodian; else, here, the server of the
    connection whose pull saved it, base) and they differ. Two servers' Observations, reports or C-CDA organizers with
    the same ids were one record: the other's range and flag put in place of this one's. One saying none (saved before
    #970) is the same, as before. also: a pull's, the server of its connection, whose records saved saying none are its
    own (#1021: where the server sends a stable meta.source, the pull's say that, and its own saved before none)."""
    a, b = _source(sent or {}), _source(here or {}, base)
    return not (a and b and b not in (a, _server(also)))


def _same_records(db, pid, data, dups, olds, whole=None, source=None):
    """(#869) A result here sent again by its source saying something else of its range and flag (the source amended
    it) is the same result: updated in place ("updates"), never added as a copy, nor left out a duplicate. It's the same
    record where its row in the upload (in whole's lab days, where given) and the row here of the result here (its
    series' key, time and value as reported the same) are one record of one source (_same_record, #885: the same
    Observation by its own id, or the same report; never a key scoped to a day, which another source's results of that
    day have too, nor a hash of the result's content, which a typed or spreadsheet result's copy has too, #868). A
    re-pull of an Observation whose range its source corrected (13.5–17.5 and Low, then 12.0–15.5) added a copy beside
    the labitem updated in place: two results, and the lab day's row read the old one's Low beside the new range. (#877)
    Its value amended (LDL 162, then 165) is the same: the same record at the time of a result here, updated in place
    with its old value kept for Undo, never added beside it.

    (#879) An Observation is found by its id whichever bundle it comes in: its row here is looked for in the labitems
    of its result's import (records.labitems_of) where none with the upload's labitem key holds it, as one that came in
    a report and comes alone now (or the other way round) is under another key (a report's, its day's). One saying what
    it says here is a duplicate, its row a record here ("known": {labitem id: {row index}}, which _settle keeps no
    labitem for): it was kept as a copy with a lab day of its own beside the report's, or, amended, as another result.
    olds: {series index: (its series here, the points here at their time and value or at the time of one with another
    value, those saying something else than a copy here or at the time of one with another value)}; those of the
    second only asked about where their row, its own record's (an Observation's), is in a labitem new to the profile
    (an upload's)."""
    dups["updates"], known = {}, dups.setdefault("known", {})
    dups["was"], dups["older"] = {}, {}
    if not olds:
        return
    src = whole or data
    labs, drawer = data.get("labs") or [], _drawer(src)
    events = {str(e["id"]): e for e in src.get("events") or [] if isinstance(e, dict) and "id" in e}
    details = {str(k): d for k, d in (src.get("details") or {}).items()}
    want = {}
    for i, (_, here, other) in olds.items():
        for n in here:
            row = _row(drawer, labs[i], labs[i]["pts"][n])
            rec = row and _row_record(events.get(row[0]), details.get(row[0]), row[1])
            if rec and (rec[1] or _record_key(rec[0])) and (n in other or not whole and rec[1] and row[0] not in dups["events"]):
                want[(i, n)] = (row, rec)
    if not want:
        return
    # the results here at each time asked about, (their series' ids, time) -> [(result id, series id, its series as the
    # records have it, point)]: those of an upload's point are the ones with its value, else (#877), of a series here with
    # none, the ones with another
    group = {i: tuple(sorted(olds[i][0])) for i, _ in want}
    of, asked = {sid: g for g in group.values() for sid in g}, {(group[i], str(labs[i]["pts"][n][0])) for i, n in want}
    by_t, has = collections.defaultdict(list), collections.defaultdict(set)
    for rid, sid, imp, body, q in records.series_results(db, pid, set(of)):
        if isinstance(q, list) and q and (k := (of[sid], str(q[0]))) in asked:
            by_t[k].append((rid, sid, {**body, "imp": imp}, q))
            has[(of[sid], _point(q))].add(sid)
    here = records.events_with_keys(db, pid, {rec[0] for _, rec in want.values()})
    rows = crossmatch._rows({"events": here, "details": {str(e["id"]): e["detail"] for e in here}})
    owned = {(group[i], str(labs[i]["pts"][n][0])) for (i, n), (_, rec) in want.items() if rec[1]}
    away = {s["imp"] for k in owned for _, _, s, q in by_t.get(k, ()) if not crossmatch._row_of(rows, s, q)}
    if away:   # (#879) a row here under another labitem key than the upload's: in its result's import
        had = {e["id"] for e in here}
        here += [e for e in records.labitems_of(db, pid, away) if e["id"] not in had]
        rows = crossmatch._rows({"events": here, "details": {str(e["id"]): e["detail"] for e in here}})
    keyed = {e["id"]: e for e in here}
    bases = {r[0]: r[1] for r in db.execute("""SELECT i.id, c.fhir_base FROM imports i JOIN connections c ON c.id = i.connection_id
                                               WHERE i.profile_id=?""", (pid,))}   # (#970: a connection's records, its server)
    says = lambda p: _canon([_point(p), crossmatch.said(p)])   # noqa: E731
    sent = collections.defaultdict(set)   # (#2041) (a series' ids here, what a result says) -> the series with it, two at most
    for i, g in ((i, tuple(sorted(o[0]))) for i, o in olds.items()):
        for q in labs[i].get("pts") or []:
            if isinstance(q, list) and q and len(who := sent[(g, says(q))]) < 2:
                who.add(i)
    pools = _pools(by_t, rows, keyed, says, sent)
    given = set()   # (a record here, its source, what's said of it) an upload's result has taken
    for (i, n), (row, rec) in want.items():
        p, g = labs[i]["pts"][n], group[i]
        said, src, found, twice = says(p), _source(events.get(row[0]) or {}), [], False
        for k in ([("own", rec[1]), ("bare", rec[0])] if rec[1] else [("item", rec[0])]):
            pool = pools.get((g, str(p[0]), *k))
            if pool is None or k[0] != "own" and not _record_key(rec[0]):
                continue
            if (id(pool), src, said) in given:   # another of the upload's says the same of it
                twice = True
                continue
            took = set()
            # (#2041) two of an export's imports have the record, each its own version: no other's place is taken by one
            # whose upload has the one here too ("of": by which series), nor one another took
            for c in [*pool["as"].get(said, ()), *pool["open"], *pool["of"].get(i, ())]:
                if c["rid"] in took or c["taken"] or c["point"] != _point(p) and c["sid"] in has.get((g, _point(p)), ()):
                    continue
                if _same_lab_source(events.get(row[0]), keyed[c["at"][0]], bases.get(keyed[c["at"][0]]["imp"]), source):
                    found.append(({"result": c["rid"], "event": c["at"][0], "row": c["at"][1], "at": None if whole else row}, c["q"]))
                    took.add(c["rid"])
                    c["taken"] = True
            if took:
                pool["open"] = [c for c in pool["open"] if not c["taken"]]
                given.add((id(pool), src, said))
        if not found and not twice:
            continue
        dups["copies"].get(i, set()).discard(n)
        dups["brings"].get(i, {}).pop(n, None)
        if not whole:   # its row a record here: no labitem kept for it
            known.setdefault(row[0], set()).add(row[1])
        if any(_point(q) != _point(p) or crossmatch.said(q) != crossmatch.said(p) for _, q in found):
            # an older version never takes a newer one's place: what's here stays, and the review says so. A pull's is
            # its source's own as it is now
            at = [keyed[u["event"]] for u, _ in found]
            ver = _row_ver(events.get(row[0]) or {}, rec[1], row[1])
            ages = ["newer" if whole else _row_age(ver, _row_ver(e, _row_record(e, e.get("detail"), u["row"])[1], u["row"]))
                    for (u, _), e in zip(found, at)]
            dups["was"].setdefault(i, {})[n] = (next(q for _, q in found if _point(q) != _point(p) or crossmatch.said(q) != crossmatch.said(p)),
                                                None in ages)
            if "older" in ages:
                dups["points"].setdefault(i, set()).add(n)
                dups["older"].setdefault(i, {})[n] = [u for u, _ in found]
                continue
            dups["points"].get(i, set()).discard(n)
            dups["updates"].setdefault(i, {})[n] = [u for u, _ in found]
        else:   # (#879) the same record saying the same: a duplicate
            dups["points"].setdefault(i, set()).add(n)


def _pools(by_t, rows, keyed, says, sent):
    """The results here an upload's may be sent again of (_same_records), each with its row, by the record that row is
    (_same_record: its own, "own"; else its labitem's, "bare" where the row has none of its own, "item" for a row sent
    with none), so each is looked at once however many the upload sends: {(series' ids, time, which, key): {"as": {what
    one says: [those]}, "of": {the one series of the upload that has it as it is: [those]}, "open": [those none has]}}."""
    out, at_row = {}, collections.defaultdict(list)
    for (g, t), results in by_t.items():
        for rid, sid, s, q in results:
            if at := crossmatch._row_of(rows, s, q):
                at_row[at].append({"rid": rid, "sid": sid, "q": q, "at": at, "point": _point(q), "says": says(q), "taken": False, "g": g, "t": t})
    for at, cs in at_row.items():
        e, sure = keyed[at[0]], True
        if len({c["says"] for c in cs}) > 1:   # (#2041) two sources' results, one import's now: the one its row says
            r = e["detail"]["rows"][at[1]]
            told = [c for c in cs if _as_row(c["q"], r)]
            sure = len({c["says"] for c in told}) == 1   # (can't be told: only one saying the same is it, none is updated)
            cs = told if sure else cs
        k, own = _row_record(e, e.get("detail"), at[1])
        for c in cs:
            for which in ([("own", own), ("item", k)] if own else [("bare", k), ("item", k)]):
                pool = out.setdefault((c["g"], c["t"], *which), {"as": collections.defaultdict(list), "of": collections.defaultdict(list), "open": []})
                pool["as"][c["says"]].append(c)
                who = sent.get((c["g"], c["says"])) or ()
                if sure and len(who) < 2:
                    (pool["of"][next(iter(who))] if who else pool["open"]).append(c)
    return out


def _as_row(q, row):
    """Whether result q has a range and a flag where its drawer row does, and none where it has none."""
    has = lambda n: len(row) > n and bool(str(row[n] if row[n] is not None else "").strip())   # noqa: E731
    said = crossmatch.said(q)
    return (said[:2] != (None, None), bool(str(q[4] if len(q) > 4 and q[4] is not None else "").strip())) == (has(3), has(4))


def _row(drawer, s, p):
    """Point p's row in the upload's lab days (crossmatch._row_of: (event id as text, row index)), or None."""
    at = crossmatch._row_of(drawer, s, p) if isinstance(p, list) and p else None
    return (str(at[0]), at[1]) if at else None


def _settle(data, dups, kept, anyway=None):
    """What's kept of the results already here, and the rows and lab days that go with them (#868). Each copy comes
    with its own row: the row's labitem is kept with it (its key here or not, so a typed row, keyed by its test, time
    and value, is kept with the range it brings), and its lab day with that; a copy the upload gives no row is left
    out, a duplicate, so no point is kept without its lab day (one was, its row left out by key: Type them in's "won't
    be saved again" saved it, and util.js labDraws put it in every lab day of its date); a vital's is kept, as no vital
    has a row (_vital, #880). anyway: {series index: {point index}}, results here kept anyway (keep()), whose rows are
    kept too, none left out. Then the results new to the profile with their rows (_new_with_rows, #878), the lab days
    (_settle_labdays, kept: events kept anyway), and the rows kept bring their results here as copies (_with_rows).
    A labitem the profile has already (a duplicate) is kept with those rows only (#887: "rows", {labitem id: {row
    index}}, trim() leaving out the rest): ticking one result of a report uploaded again added its others too, each
    kept for its row (_with_rows), and a second lab day of all of them."""
    labs, drawer = data.get("labs") or [], _drawer(data)
    at = dups["at"] = {}
    rows = dups.setdefault("rows", {})
    dups.setdefault("copies", {}), dups.setdefault("brings", {})
    # (#879) a labitem new to the profile keeps no row that's a record here (the same Observation in another bundle,
    # _same_records' "known"): holding nothing else, it's a duplicate
    held = {str(k): d for k, d in (data.get("details") or {}).items()}
    for eid, rs in (dups.get("known") or {}).items():
        if eid not in kept and eid not in dups["events"] and eid not in rows:
            left = set(range(len((held.get(eid) or {}).get("rows") or []))) - rs
            if left:
                rows[eid] = left
            else:
                dups["events"].add(eid)
    # (#869) a labitem whose rows are updated in place isn't added again for a copy's row: that copy is left out
    updated = {u["at"][0] for us in (dups.get("updates") or {}).values() for ul in us.values() for u in ul if u["at"]}
    for i, ns in list(dups["copies"].items()) + list((anyway or {}).items()):
        for n in sorted(ns):
            row = _row(drawer, labs[i], labs[i]["pts"][n])
            if row and row[0] not in updated:
                at.setdefault(i, {})[n] = row
                if row[0] in dups["events"] or row[0] in rows:   # (#887) a duplicate, kept for this row
                    rows.setdefault(row[0], set()).add(row[1])
                dups["events"].discard(row[0])   # its row with it
            elif not _vital(labs[i]):   # no row of its own here: left out (a vital has none, #880: kept)
                leave_out(dups, i, n)
    _new_with_rows(data, dups, drawer)
    _settle_labdays(data, dups, kept)
    _with_rows(data, dups, drawer)


def _new_with_rows(data, dups, drawer):
    """(#878) A result new to the profile, a text result too, is kept with its row, so none is saved without one: where
    its labitem is a duplicate by key (a report sent again with a result added; another source's results of that day,
    under the same day's key; a duplicate's text result ticked to add anyway, #901), it's kept with that row (_settle's
    "rows", #887), and its lab day with it. They were saved with no row and no lab day: the Timeline's badge counted
    them in every lab day of their date (util.js labDraws) while no drawer listed them."""
    labs, rows, placed = data.get("labs") or [], dups["rows"], dups.get("placed") or {}   # (_anothers' say which of rows alike is theirs)
    for i, s in enumerate(labs):
        if not isinstance(s, dict):
            continue
        here = (dups["points"].get(i, set()) | dups["copies"].get(i, set()) | set((dups.get("updates") or {}).get(i, ())),
                dups["txt"].get(i, set()))   # (a copy's row is _settle's to keep or leave out, an update's is here)
        for field, drop in zip(("pts", "txt"), here):
            for n, p in enumerate(s.get(field) or []):
                row = n not in drop and (placed.get((i, int(field == "txt"), n)) or _row(drawer, s, p))
                if row and (row[0] in dups["events"] or row[0] in rows):
                    rows.setdefault(row[0], set()).add(row[1])
                    dups["events"].discard(row[0])


def _vital(s):
    """(#880) Whether series s is a visit's Vitals (a heart rate, a blood pressure): readings no lab day lists, with no
    row of their own (records.py, the page's labDraws, and crossmatch.lab_faults leave them out alike). A copy of one
    already here is kept with what it brings without a row: left out, a portal's heart rate with its range and High
    beside a hospital's with none left the reading with neither."""
    return isinstance(s, dict) and s.get("panel") == "Vitals"


def leave_out(dups, i, n):
    """Series i's point n, a copy of a result already here, left out after all: a duplicate (a sync's, #868)."""
    if n in dups["copies"].get(i, ()):
        dups["copies"][i].discard(n)
        dups["brings"].get(i, {}).pop(n, None)
        dups["at"].get(i, {}).pop(n, None)
        dups["points"].setdefault(i, set()).add(n)


def _with_rows(data, dups, drawer):
    """(#846) A result already here whose row in the upload's lab day is kept (the row's result new to the profile:
    another file's report of it) is kept with it, a copy ("brings" "row"), so the row reads its own result's flag as
    every row does (#782, drawer.js rowPoint; the row matched as crossmatch._row_of matches it): left out, the lab day of
    a spreadsheet with no range said "Out of range: None" beside a C-CDA's copies with theirs and High. A row its
    labitem isn't kept with (#887: _settle's "rows") isn't one."""
    labs, rows = data.get("labs") or [], dups.get("rows") or {}
    for i, drop in dups["points"].items():
        for n in sorted(drop):
            row = _row(drawer, labs[i], labs[i]["pts"][n])
            if row and row[0] not in dups["events"] and row[1] in rows.get(row[0], (row[1],)):
                drop.discard(n)
                dups["copies"].setdefault(i, set()).add(n)
                dups["brings"].setdefault(i, {})[n] = "row"
                dups["at"].setdefault(i, {})[n] = row


def _settle_labdays(data, dups, kept):
    """A lab day goes with its results: kept while any result is kept, dropped when all are dropped."""
    for day, ids in _labdays(data).items():
        if not ids:
            continue
        if all(i in dups["events"] for i in ids):
            if day not in kept:
                dups["events"].add(day)
        else:
            dups["events"].discard(day)


def keep(data, dups, refs):
    """dups less the duplicates chosen to save anyway: refs "e:<event id>" and "s:<series index>"; and less the
    changes ticked to leave out (#955): refs "x:<event id>" and "x:<path>#<index>" (an entry of a list), each record
    here kept as it is, a duplicate; "x:r<series index>-<point index>" a result left as it is, and "u:r..." one left as
    it is (this upload's is the older version) updated all the same."""
    dups = copy.deepcopy(dups)
    refs = {str(r) for r in refs or ()}
    c = dups.get("changed") or {}
    for r in refs:
        if r.startswith("x:") and "#" in r and r.rsplit("#", 1)[1].isdigit():
            path, n = r[2:].rsplit("#", 1)
            (c.get("meta") or {}).get(path, set()).discard(int(n))
            (c.get("entries") or {}).pop((path, int(n)), None)
        elif (m := re.fullmatch(r"x:r(\d{1,9})-(\d{1,9})", r)) and (us := (dups.get("updates") or {}).get(int(m[1]), {}).pop(int(m[2]), None)):
            dups["points"].setdefault(int(m[1]), set()).add(int(m[2]))   # a result left as it is here
            dups.setdefault("older", {}).setdefault(int(m[1]), {})[int(m[2])] = us
        elif (m := re.fullmatch(r"u:r(\d{1,9})-(\d{1,9})", r)) and (us := (dups.get("older") or {}).get(int(m[1]), {}).pop(int(m[2]), None)):
            dups["points"].get(int(m[1]), set()).discard(int(m[2]))   # one this file is the older for, updated all the same
            dups["updates"].setdefault(int(m[1]), {})[int(m[2])] = us
        elif r.startswith("x:"):
            (c.get("events") or set()).discard(r[2:])
            (c.get("rows") or {}).pop(r[2:], None)
    days = _labdays(data)
    kept = {r[2:] for r in refs if r.startswith("e:")}
    for day, ids in days.items():
        if day in kept:
            kept.update(ids)                 # a lab day kept keeps its results
        elif kept & set(ids):
            kept.add(day)                    # a result kept keeps its day
    dups["events"] -= kept
    for e in kept:   # (#887) kept whole, every row
        dups.get("rows", {}).pop(e, None)
    # (#1534) and each row's result with it, as _with_rows keeps a point's: a text result, and one updated in place, is
    # added with its row (left out, its row was saved with no result of its own)
    labs, drawer = data.get("labs") or [], _drawer(data)
    in_kept = lambda i, field, n: (row := _row(drawer, labs[i], (labs[i].get(field) or [])[n])) and row[0] in kept   # noqa: E731
    for i, ns in dups["txt"].items():
        ns -= {n for n in ns if in_kept(i, "txt", n)}
    for i, us in (dups.get("updates") or {}).items():
        for n in [n for n in us if in_kept(i, "pts", n)]:
            del us[n]
    anyway = {}
    for r in refs:
        if r.startswith("s:") and r[2:].isdigit():
            i = int(r[2:])
            anyway[i] = dups["points"].pop(i, set())
            dups["txt"].pop(i, None)
            dups["series"].discard(i)
    # a result kept anyway keeps its row and lab day (#868), and an event kept its rows' results already here, as
    # copies (#846)
    _settle(data, dups, kept, anyway)
    return dups


def held_by(db, pid, data, dups):
    """{import id: {"allergies", "results", "problems", "records" (any other): how many}}: the records here that data has
    too, by the one import that holds each: left out as here already, or updated in place. An import of data goes on
    needing them: undoing that one takes them although data's file had them, which Import history's Undo says
    (history.entries)."""
    out = collections.defaultdict(collections.Counter)

    def held(imps, kind):
        if len(imps) == 1:   # (one that two imports hold stays by the other)
            out[next(iter(imps))][kind] += 1
    dup = {e["key"] for e in data.get("events") or [] if isinstance(e, dict) and isinstance(e.get("key"), str)
           and str(e.get("id")) in dups["events"] and not e.get("hidden") and e.get("k") not in ("lab", "labitem")}
    here = collections.defaultdict(set)
    for e in records.events_with_keys(db, pid, dup):
        here[e.get("key")].add(e["imp"])
    for imps in here.values():
        held(imps, "records")
    labs = {i: s for i, s in enumerate(data.get("labs") or []) if isinstance(s, dict)
            and any((dups.get(k) or {}).get(i) for k in ("points", "txt", "updates"))}
    hashes = records.key_hashes(db, [s.get("key") for s in labs.values()])
    known = records.known_series(db, pid, hashes.values())
    of = {sid: h for h, sids in known.items() for sid in sids}
    by, has = {}, collections.defaultdict(set)   # result id -> its import; (its series' key, a result) -> the imports with it
    for rid, sid, imp, _, q in records.series_results(db, pid, of):
        by[rid] = imp
        has[(of[sid], _point(q))].add(imp)
    for sid, imp, txt in records.series_texts(db, pid, of):
        for t in txt:
            has[(of[sid], _text(t))].add(imp)
    for i, s in labs.items():
        h, same = hashes.get(s.get("key")), {**((dups.get("older") or {}).get(i) or {}), **((dups.get("updates") or {}).get(i) or {})}
        for n in {*dups["points"].get(i, ()), *same}:
            held({by[u["result"]] for u in same[n] if u["result"] in by} if n in same else has.get((h, _point(s["pts"][n])), ()), "results")
        for n in dups["txt"].get(i, ()):
            held(has.get((h, _text(s["txt"][n])), ()), "results")
    lists, have = _meta_lists(data), collections.defaultdict(set)
    if any(dups["meta"].values()):
        for r in db.execute("SELECT id, meta FROM imports WHERE profile_id=?", (pid,)):
            for path, items in _meta_lists(records.meta_of(r["meta"])).items():
                for x in items:
                    have[(path, _entry(x))].add(r["id"])
    for path, ns in dups["meta"].items():
        for n in ns:
            x = lists[path][n]
            held(have.get((path, _entry(x))) or have.get((path, _entry_before(x)), ()),
                 "records" if path != "problems" else "allergies" if isinstance(x, dict) and x.get("type") == "Allergy" else "problems")
    return {imp: dict(n) for imp, n in out.items() if imp is not None}


def trim(data, dups):
    """A copy of data without the duplicates: a labitem kept for some of its rows only (#887, find()'s "rows") with
    those, its abn their flagged rows, and a lab day kept with less than it had said for what it holds (#889,
    common.lab_day_counted: "1 lab result · Potassium"), not the 4 of the report it was and their tests."""
    skip, part = dups["events"], dups.get("rows") or {}
    out = {k: copy.deepcopy(v) for k, v in data.items() if k not in ROWS}
    out["events"] = [copy.deepcopy(e) for e in data.get("events") or [] if not (isinstance(e, dict) and str(e.get("id")) in skip)]
    details, less = {}, set()
    for k, d in (data.get("details") or {}).items():
        if str(k) in skip:
            continue
        d = copy.deepcopy(d)
        if isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list):
            d["ids"] = [i for i in d["ids"] if str(i) not in skip]
            if len(d["ids"]) < len(data["details"][k]["ids"]) or any(str(i) in part for i in d["ids"]):
                less.add(str(k))
        elif str(k) in part and isinstance(d, dict):   # (#887) its rows of what's kept
            d.update({f: [x for r, x in enumerate(d[f]) if r in part[str(k)]] for f in ("rows", "keys") if isinstance(d.get(f), list)})
        details[k] = d
    out["details"] = details
    held = {str(k): d for k, d in details.items()}
    bodies = {str(e.get("id")): e for e in out["events"] if isinstance(e, dict)}
    for i in part:   # (#887) a labitem kept for some of its rows: its abn their flagged ones (#889)
        if i in bodies and isinstance(held.get(i), dict) and isinstance(held[i].get("rows"), list):
            n = sum(1 for r in held[i]["rows"] if isinstance(r, list) and len(r) > 4 and r[4])
            bodies[i].pop("abn", None)
            bodies[i].update({"abn": n} if n else {})
    common.lab_days_counted(out["events"], held, less)
    out["costs"] = [copy.deepcopy(c) for c in data.get("costs") or []
                    if not (isinstance(c, dict) and c.get("id") is not None and str(c["id"]) in skip)]
    labs = []
    for i, s in enumerate(data.get("labs") or []):
        if not isinstance(s, dict):
            labs.append(s)
            continue
        if i in dups["series"]:
            continue
        drop_p, drop_t = dups["points"].get(i, set()) | set((dups.get("updates") or {}).get(i, ())), dups["txt"].get(i, set())   # (updated in place, #869)
        pts = [copy.deepcopy(p) for n, p in enumerate(s.get("pts") or []) if n not in drop_p]
        txt = [copy.deepcopy(t) for n, t in enumerate(s.get("txt") or []) if n not in drop_t]
        if (s.get("pts") or s.get("txt")) and not (pts or txt):
            continue   # every result in it is there already
        s = {**copy.deepcopy(s), "pts": pts, "n": len(pts)}
        s.pop(common.RECORDS, None)   # (never saved)
        if "txt" in s or txt:
            s["txt"] = txt
        labs.append(s)
    out["labs"] = labs
    for path, drop in dups["meta"].items():
        if not drop:
            continue
        top, _, sub = path.partition(".")
        holder = out.get(top) if sub else out
        name = sub or top
        if isinstance(holder, dict) and isinstance(holder.get(name), list):
            holder[name] = [x for n, x in enumerate(holder[name]) if n not in drop]
    # (#955) each record saved says the date of the upload it came in where its importer says none (VER's "of")
    own = _own_date(data)
    mine = lambda x: isinstance(x, dict) and _record_key(x.get("key")) and x.get("k") not in ("lab", "labitem")   # noqa: E731
    out["events"] = [_versioned(e, own) if mine(e) else e for e in out["events"]]
    for items in _meta_lists(out).values():
        items[:] = [_versioned(x, own) if mine(x) else x for x in items]
    pays = (out.get("outOfPocket") or {}).get("payments") if isinstance(out.get("outOfPocket"), dict) else None
    if isinstance(pays, list):   # (#1956) "before" finds a payment saved earlier; it is never saved
        pays[:] = [{k: v for k, v in x.items() if k not in (BEFORE, REREAD)} if isinstance(x, dict) else x for x in pays]
    for e in out["events"]:
        if isinstance(e, dict):
            e.pop(REREAD, None)   # (never saved either)
    return out


def adds_anything(trimmed):
    """Whether saving trimmed would add any records (events, results, or entries of the profile-wide lists)."""
    if trimmed["events"] or trimmed["costs"] or any(isinstance(s, dict) for s in trimmed["labs"]):
        return True
    return any(_meta_lists(trimmed).values())


def documents(data):
    return sum(1 for d in (data.get("details") or {}).values()
               if isinstance(d, dict) and d.get("type") == "file" and d.get("url"))


def _latest(rows, n=SAMPLES):
    return sorted(rows, key=lambda r: r["t"], reverse=True)[:n]


def _sample_value(p):
    """A result point's value as the review's samples say it: as reported, else its number where the value as reported
    has more in it than its number (its unit: "82 mm[Hg]"), as it reads by the one reader of a number ("4,5", "<5",
    "1,200", "=<5" and "1.2E-3" are their numbers, #874: PLAIN, a reader of its own, said "=<5" as "5")."""
    shown = str(p[5]) if len(p) > 5 and p[5] not in (None, "") else ""
    x = crossmatch._num(p[1]) if len(p) > 1 else None
    if x is not None and (not shown or re.search(r"\d", shown) and not any(r[2] == x for r in _readings(p[0], shown))):
        return f"{x:g}"
    return shown


def samples(new):
    """A few of what's new for the review screen (#282), latest first, SAMPLES of each: {"events": {kind: [{"t",
    "title"}]} (visible events), "results": [{"t", "name", "value", "unit"}] (the value as reported), "allergies",
    "problems": [{"t", "title"}], "upcoming", "payments", "family": [{"t", "title"}]}. Each "t" as the records give it, its offset kept, which
    the review says as a day in the person's zone as the Timeline does (#1102: cut to its source's date, a stay at 21:40
    in Chicago was a day before the Timeline's); a problem's and an allergy's a date, as the Overview's."""
    by_kind = collections.defaultdict(list)
    for e in new.get("events") or []:
        if isinstance(e, dict) and not e.get("hidden"):
            by_kind[str(e.get("k"))].append({"t": str(e.get("t") or ""), "title": str(e.get("title") or "")})
    results = []
    for s in new.get("labs") or []:
        if not isinstance(s, dict):
            continue
        for p in s.get("pts") or []:
            if isinstance(p, list) and p:   # (its value said once it's among the few shown: _sample_value)
                results.append({"t": str(p[0]), "name": str(s.get("name") or ""), "value": p, "unit": str(s.get("unit") or "")})
        for t in s.get("txt") or []:
            if isinstance(t, list) and len(t) > 1:
                results.append({"t": str(t[0]), "name": str(s.get("name") or ""), "value": str(t[1]), "unit": ""})
    probs = [p for p in new.get("problems") or [] if isinstance(p, dict)]
    listed = lambda rows: _latest([{"t": str(p.get("date") or "")[:10], "title": str(p.get("name") or "")} for p in rows])
    return {"events": {k: _latest(v) for k, v in sorted(by_kind.items())},
            "results": [{**r, "value": _sample_value(r["value"]) if isinstance(r["value"], list) else r["value"]} for r in _latest(results)],
            "allergies": listed([p for p in probs if p.get("type") == "Allergy"]),
            "problems": listed([p for p in probs if p.get("type") != "Allergy"]),
            "upcoming": _latest([{"t": str(u.get("t") or ""), "title": str(u.get("title") or "")}
                                 for u in new.get("upcoming") or [] if isinstance(u, dict)]),
            # (#1163) a payments spreadsheet's: who was paid, and how much
            "payments": _latest([{"t": str(p.get("d") or "")[:10], "title": _paid(p)}
                                 for p in _meta_lists(new).get("outOfPocket.payments") or [] if isinstance(p, dict)]),
            # (#1201) a relative's family history: who, and what they had
            "family": _latest([{"t": str(x.get("date") or "")[:10], "title": _relative(x)}
                               for x in new.get("familyHistory") or [] if isinstance(x, dict)])}


def _relative(x):
    """A family history entry as the review lists it: "Mother · Type 2 diabetes mellitus, Myocardial infarction"."""
    had = ", ".join(str(c.get("name")) for c in x.get("conditions") or [] if isinstance(c, dict) and c.get("name"))
    return str(x.get("relation") or "Relative") + (f" · {had}" if had else "")


def _paid(p):
    a = p.get("amount") if isinstance(p.get("amount"), (int, float)) else 0.0
    return f"{p.get('payee') or ''} · " + (f"${a:,.2f}" if a >= 0 else f"${-a:,.2f} refund")


def report(data, dups, summarise):
    """For the page: what's new (counts by kind, as jobs.summarise counts them, and a few of each: samples), the date
    range the upload covers, and the duplicates (counted, and listed with a ref to keep one anyway; an entry of the
    profile-wide lists, an allergy or a problem, with none), and how many results already here it adds as copies with
    its own report of them (#846: "copies", counted in what's new too)."""
    new = trim(data, dups)
    whole = summarise(data)
    out = summarise(new)
    out["counts"]["documents"] = documents(new)
    out["samples"] = samples(new)
    out["range"] = whole["range"]
    events = {str(e.get("id")): e for e in data.get("events") or [] if isinstance(e, dict)}
    changed = dups.get("changed") or {"events": set(), "meta": {}}   # (#920) updated in place, not skipped
    skipped = {i for i in dups["events"] if i not in changed["events"]}
    kinds = collections.Counter(str(events[i].get("k")) for i in skipped if i in events and not events[i].get("hidden"))
    items = [{"ref": "e:" + i, "kind": str(e.get("k")), "t": str(e.get("t") or ""), "title": str(e.get("title") or "")}
             for i, e in events.items() if i in skipped and not e.get("hidden")]
    results = 0
    for i, s in enumerate(data.get("labs") or []):
        if not isinstance(s, dict):
            continue
        n = len(dups["points"].get(i, ())) + len(dups["txt"].get(i, ()))
        if n:
            results += n   # text results' too, as jobs.summarise counts them (#1103)
            # the days its duplicates are from (#490), text results' too: the first, and the last where it's another (as
            # times, said as days in the person's zone by the page, #1102)
            days = sorted(str(x[0]) for key, rows in (("points", s.get("pts")), ("txt", s.get("txt")))
                          for k, x in enumerate(rows or []) if k in dups[key].get(i, ()) and isinstance(x, list) and x and x[0])
            item = {"ref": f"s:{i}", "kind": "results", "t": days[0] if days else "", "title": str(s.get("name") or ""), "n": n}
            if days and days[-1] != days[0]:
                item["to"] = days[-1]
            items.append(item)
    # the profile-wide lists' entries there already (#497), listed too, with no ref: an entry isn't added twice
    lists = _meta_lists(data)
    listed = lambda path, x: ("allergy" if x.get("type") == "Allergy" else "problem") if path == "problems" else \
        "family" if path == "familyHistory" else path   # noqa: E731 (#1134: a relative's family history)
    for path, drop in dups["meta"].items():
        for n in sorted(drop - changed["meta"].get(path, set())):
            x = lists.get(path, [])[n] if n < len(lists.get(path, [])) else None
            if isinstance(x, dict):
                items.append({"ref": None, "kind": listed(path, x), "t": str(x.get("date") or x.get("t") or x.get("d") or "")[:10],
                              "title": _paid(x) if path == "outOfPocket.payments" else   # (#1163: a payment, by who and how much)
                              str((x.get("relation") if path == "familyHistory" else None) or x.get("name") or x.get("title") or "")})
    # (#920) what's updated in place, by kind: "1 medication and 1 problem already here ... updated"
    said = collections.Counter(str(events[i].get("k")) for i in changed["events"] if i in events)
    said.update(listed(path, lists[path][n]) for path, ns in changed["meta"].items() for n in ns)
    # (#955) and each by name, with what it changes and its ref to leave it out ("x:"), as here it reads
    named = [{"ref": "x:" + i, "kind": str(events[i].get("k")), "t": str(events[i].get("t") or ""),
              "title": str(events[i].get("title") or ""),
              "what": [w for row in (changed.get("rows") or {}).get(i) or [] for w in row[4]][:8]}
             for i in sorted(changed["events"], key=lambda i: (str(events[i].get("t") or ""), i)) if i in events]
    named += [{"ref": f"x:{path}#{n}", "kind": listed(path, lists[path][n]), "t": str(lists[path][n].get("date") or lists[path][n].get("t") or lists[path][n].get("d") or "")[:10],
               "title": _paid(lists[path][n]) if path == "outOfPocket.payments" else str(lists[path][n].get("name") or lists[path][n].get("title") or ""), "what": (changed.get("entries") or {}).get((path, n), (0, 0, 0, []))[3]}
              for path, ns in sorted(changed["meta"].items()) for n in sorted(ns) if n < len(lists.get(path, []))]
    items.sort(key=lambda x: (x["t"], x["title"]))
    out["duplicates"] = {"events": sum(kinds.values()), "kinds": dict(sorted(kinds.items())), "results": results,
                         "other": sum(len(v) for v in dups["meta"].values()) - sum(len(v) for v in changed["meta"].values()),
                         # (#920) records here their source sends again saying something else, updated in place
                         "changed": {"n": sum(said.values()), "kinds": dict(sorted(said.items())), "items": named[:ITEMS_SHOWN]},
                         "items": items[:ITEMS_SHOWN], "more": max(0, len(items) - ITEMS_SHOWN),
                         # (#846) results already here, added with what this upload's report says of them, which the review says,
                         # and what each brings (#868: its report's range, its flag, or its own lab day's row)
                         "copies": sum(len(v) for v in (dups.get("copies") or {}).values()),
                         "brings": dict(sorted(collections.Counter(w for v in (dups.get("brings") or {}).values() for w in v.values()).items())),
                         # (#869) results here that their source sends again, updated in place with what it says now
                         "updates": updates(dups),
                         # each by name with what it changes, its ref to leave it as it is, and "unsure" where nothing says
                         # which is the newer; and those left as they are, this file's being the older, its ref to update it all the same
                         "updated": _results_said(data, dups, dups.get("updates") or {}, "x"),
                         "older": _results_said(data, dups, dups.get("older") or {}, "u")}
    out["total"] = whole["counts"]
    out["new"] = adds_anything(new) or bool(updates(dups)) or bool(changes(dups))
    return out


def _results_said(data, dups, which, does):
    """The results here that the upload's (which: {series index: the point indexes}) say something else of, for the
    review: [{"ref", "kind", "t", "title", "what": [[field, here, in the upload]], "unsure"}], ITEMS_SHOWN at most.
    does: what its ref asks keep() for, "x" (leave the one here as it is) or "u" (update it)."""
    out = []
    for i, ns in which.items():
        s = data["labs"][i]
        for n in ns:
            p, (q, unsure) = s["pts"][n], dups["was"][i][n]
            what = [[f, a, b] for f, a, b in (("value", _sample_value(q), _sample_value(p)), ("range", _range_said(q), _range_said(p)),
                                              ("flag", *(str(x[4] or "") if len(x) > 4 else "" for x in (q, p)))) if a != b]
            out.append({"ref": f"{does}:r{i}-{n}", "kind": "results", "t": str(p[0]), "title": str(s.get("name") or ""), "what": what,
                        **({"unsure": True} if unsure else {})})
    return sorted(out, key=lambda x: (x["t"], x["title"]))[:ITEMS_SHOWN]


def _range_said(p):
    lo, hi, _, edge = crossmatch.said(p)
    if lo is None and hi is None:
        return ""
    return f"{lo:g}–{hi:g}" if lo is not None and hi is not None else \
        f"{'>' if edge else '≥'}{lo:g}" if lo is not None else f"{'<' if edge else '≤'}{hi:g}"


def updates(dups):
    """How many of the upload's results update a result here in place (#869: find()'s "updates")."""
    return sum(len(v) for v in (dups.get("updates") or {}).values())


def changes(dups):
    """How many of the upload's records update one here in place (#920: find()'s "changed")."""
    c = dups.get("changed") or {}
    return len(c.get("events") or ()) + sum(len(v) for v in (c.get("meta") or {}).values())


def change(db, pid, iid, data, dups, stored):
    """Save find()'s "changed" (#920), once import iid is saved: each record here that its source sent again saying
    something else takes what it says now (#955: what _changed worked out, a field the upload leaves out kept as it
    is here), its body, details and Costs row (a document's file kept by stored(url), as an upload's are), or its entry
    of a list (sync._apply_meta), with what each was kept (sync_changes) so undoing import iid puts it back
    (sync.unapply), as a sync's changes are. -> how many records here it updated"""
    from . import medications, phone_undo, profiles as prof, sync   # (they import this module)
    c, n = dups.get("changed") or {}, 0
    rows = []   # (the record here, what it'll be: its body, details and Costs row)
    for i in sorted(c.get("events") or ()):
        for rid, body, d, cost, _ in (c.get("rows") or {}).get(i) or []:
            r = db.execute("SELECT id, body, detail, cost FROM events WHERE id=? AND profile_id=?", (rid, pid)).fetchone()
            if r is not None:
                rows.append((r, body, d, cost))
    # (#960) a medication its source renames: what hangs on it follows it (medications.follow), as a person's rename
    meds = None
    if medications.renames((records._dec(r["body"]), body) for r, body, *_ in rows):
        meds = phone_undo.without(db, pid, iid) if config.PHONE else medications.of_records(db, pid)
    for r, body, d, cost in rows:
        old_b, old_d = records._dec(r["body"]), records._dec(r["detail"])
        old_c = records._dec(r["cost"]) if r["cost"] is not None else None
        sent = d
        d = sync._file_url(old_d, d)   # (the file it points at stays the one here)
        if isinstance(d, dict) and d.get("type") == "file" and not d.get("url") and isinstance(sent, dict) and sent.get("url"):
            one = {"x": dict(sent)}
            keep_docs, _ = prof.index_documents(db, pid, one, stored)
            prof.link_documents(db, iid, keep_docs)
            d = one["x"]
        db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                   (iid, r["id"], records._enc({"body": old_b, "detail": old_d, "cost": old_c})))
        db.execute("UPDATE events SET body=?, detail=?, cost=?, cost_seq=IFNULL(cost_seq, 0) WHERE id=?",
                   (records._enc(body), None if d is None else records._enc(d), None if cost is None else records._enc(cost), r["id"]))
        n += 1
    if meds is not None:
        sync.moved(db, iid, phone_undo.followed(db, pid, iid, meds) if config.PHONE else medications.follow(db, pid, meds))
    entries = [(target, path, key, entry) for (path, k), (target, key, entry, _) in sorted((c.get("entries") or {}).items())
               if k in (c.get("meta") or {}).get(path, ())]
    if entries:
        n += sync._apply_meta(db, iid, entries)
    if n:
        records._bump(db, pid)
    return n


def update(db, pid, iid, data, dups, rows=True):
    """Save find()'s updates (#869), once import iid is saved: each result here that its source sent again takes the
    point it sends now (its range, flag and edge), and its drawer row the row it sends now (rows: false where the row's
    labitem is updated in place whole, as a sync's are), with what each was kept (sync_changes, by the row's event: an
    earlier change of that event in this import gets them added) so undoing import iid puts them back (sync.unapply).
    -> how many of data's results updated one here"""
    labs = data.get("labs") or []
    details = {str(k): d for k, d in (data.get("details") or {}).items()}
    sent_by = {str(e["id"]): e for e in data.get("events") or [] if isinstance(e, dict) and "id" in e}
    by_event, n = collections.defaultdict(list), 0
    for i, us in (dups.get("updates") or {}).items():
        for k, ul in us.items():
            n += 1
            for u in ul:
                by_event[u["event"]].append((labs[i]["pts"][k], u))
    for eid, items in by_event.items():
        r = db.execute("SELECT body, detail, cost FROM events WHERE id=? AND profile_id=?", (eid, pid)).fetchone()
        if r is None:
            continue
        detail = records._dec(r["detail"])
        after, before, body = copy.deepcopy(detail), [], records._dec(r["body"]) or {}
        vers = {}   # which version each row is now, for a later upload to tell whether it's older
        for p, u in items:
            old = db.execute("SELECT body FROM results WHERE id=? AND profile_id=?", (u["result"], pid)).fetchone()
            if old is None:
                continue
            before.append([u["result"], records._dec(old["body"])])
            edits.follow_result(db, u["result"], p)
            db.execute("UPDATE results SET body=? WHERE id=?", (records._enc(p), u["result"]))
            sent = (details.get(u["at"][0]) or {}).get("rows") if rows and u["at"] else None
            if sent and u["at"][1] < len(sent) and isinstance(after, dict) and u["row"] < len(after.get("rows") or []):
                after["rows"][u["row"]] = copy.deepcopy(sent[u["at"][1]])
                ev = sent_by.get(u["at"][0]) or {}
                got = _row_ver(ev, _row_record(ev, details.get(u["at"][0]), u["at"][1])[1], u["at"][1])
                vers[_row_record(body, detail, u["row"])[1] or f"#{u['row']}"] = {"of": "", **got}   # (never the first upload's date)
        if not before:
            continue
        had = db.execute("SELECT id, previous FROM sync_changes WHERE import_id=? AND event_id=?", (iid, eid)).fetchone()
        if had:
            prev = records._dec(had["previous"])
            db.execute("UPDATE sync_changes SET previous=? WHERE id=?", (records._enc({**prev, "results": (prev.get("results") or []) + before}), had["id"]))
        else:
            db.execute("INSERT INTO sync_changes(import_id, event_id, previous) VALUES(?, ?, ?)",
                       (iid, eid, records._enc({"body": records._dec(r["body"]), "detail": detail,
                                                "cost": records._dec(r["cost"]) if r["cost"] is not None else None, "results": before})))
        if after != detail or vers:
            v = body.get(VER) if isinstance(body.get(VER), dict) else {}
            body = {**body, **({VER: {**v, "rows": {**(v.get("rows") or {}), **vers}}} if vers else {})}
            db.execute("UPDATE events SET body=?, detail=? WHERE id=?", (records._enc(body), records._enc(after), eid))
    records._bump(db, pid)
    return n
