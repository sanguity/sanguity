"""An export's records made ready to load as one import (#2041). An export holds every import's records as each gave them,
and loaded, by an upload (importers/sanguity.py) or the command line (profiles.import_dataset), they are one import's.
What told two imports' records apart was the import alone, and a lab day finds its results by its import and its date
(crossmatch, util-app.js labDraws): two imports' lab days of one date, loaded as they were, each counted the other's
results. So join() makes the lab days of a date one, listing the lab events of each; what the export says of either
(answers, document links, each by a record's key) says it of that one. A lab day the person corrected (moved, renamed,
merged or hidden) stays its own, so the correction finds that one and takes its own results alone, as in the profile
exported; two left on one date are told apart by the tests each lists (records._row_series). Nothing else is joined: two
imports' records or series with one key stay two records.

A pure function of an export's data.json, which anyone can write: it reads and moves only what's in that file, in work
that grows with the file's size.
"""
from . import edits
from .importers import common


def imp_of(v):
    """The import an exported record says it's from (its "imp"), as text to compare; None where it says none, or what no
    export says (a file made by hand can hold anything there)."""
    return str(v) if isinstance(v, int) and abs(v) < 2**63 or isinstance(v, str) else None


def _keys(e):
    """The keys an event of the file answers to (edits.keys_of), by what an import can give alone."""
    return edits.keys_of({k: e.get(k) for k in ("key", "k", "t", "title")})


def join(data):
    """data (an export's data.json) with the lab days of each date that came from more than one import made one, in
    place, but those the person corrected (_corrected). That one is the earliest import's (one with a source key
    first), so a later export of the same profile names it the same. Does nothing where the events' ids can't tell them
    apart (importers.check refuses those)."""
    events, details = data.get("events"), data.get("details")
    if not isinstance(events, list) or not isinstance(details, dict):
        return
    if len({str(e.get("id")) for e in events if isinstance(e, dict)}) != sum(isinstance(e, dict) for e in events):
        return
    days = {}
    for e in events:
        d = details.get(str(e.get("id"))) if isinstance(e, dict) and e.get("k") == "lab" else None
        if isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list):
            days.setdefault(str(e.get("t") or "")[:10], []).append(e)
    days = [es for es in days.values() if len({imp_of(e.get("imp")) for e in es}) > 1]
    if not days:
        return
    own = _corrected(data, [e for es in days for e in es], details)
    left = [[e for e in es if str(e["id"]) not in own] for es in days]
    groups = [sorted(es, key=_first) for es in left if len({imp_of(e.get("imp")) for e in es}) > 1]
    if not groups:
        return
    was = [(g, k) for g, es in enumerate(groups) for e in es for k in _keys(e)]
    gone = set()
    for es in groups:
        _one(es, details)
        gone.update(str(e["id"]) for e in es[1:])
    common.lab_days_counted(events, details, [str(es[0]["id"]) for es in groups])
    data["events"] = [e for e in events if not (isinstance(e, dict) and str(e.get("id")) in gone)]
    for i in gone:
        details.pop(i, None)
    first = {str(es[0]["id"]) for es in groups}
    kept = {k for e in data["events"] if isinstance(e, dict) and str(e.get("id")) not in first for k in _keys(e)}
    moves = {}
    for g, k in was:
        if k not in kept:
            moves.setdefault(k, _keys(groups[g][0])[0])
    fix = data.get("corrections")
    if isinstance(fix, dict) and isinstance(fix.get("look"), list):   # an answer that names one, naming the one it's in
        fix["look"] = [{**x, "key": moves[x["key"]]} if isinstance(x, dict) and x.get("of") == "event" and isinstance(x.get("key"), str)
                       and x["key"] in moves else x for x in fix["look"]]
    _links(data, moves)


def _corrected(data, days, details):
    """The ids (as text) of the lab days that one of the export's corrections is of, or merges with another: found as
    the profile finds them (edits.apply: by key, and of those sharing it the ones holding what it held)."""
    fix = data.get("corrections")
    asked = []   # (a key, what the event held, None: whatever it held)
    for x in fix["edits"] if isinstance(fix, dict) and isinstance(fix.get("edits"), list) else []:
        if isinstance(x, dict) and x.get("action") != "result_day":   # (that one is of a result)
            asked += [(x[f], edits._held(x.get("value"), h)) for f, h in (("key", "holds"), ("other", "other_holds")) if isinstance(x.get(f), str)]
    if not asked:
        return set()
    by = {}   # (key, one thing held, or None) -> the lab days not found yet: each list is read once, however many ask
    for e in days:
        held = edits.holds("lab", details[str(e["id"])], lambda i: details.get(str(i)))
        for k in _keys(e):
            for h in (None, *held):
                by.setdefault((k, h), []).append(str(e["id"]))
    return {i for k, held in asked for h in ((None,) if held is None else held) for i in by.pop((k, h), ())}


def _first(e):
    imp = imp_of(e.get("imp"))
    keyed = isinstance(e.get("key"), str) and bool(e["key"].strip())
    return not keyed, (0, int(imp), "") if imp and imp.isascii() and imp.isdigit() and len(imp) < 20 else (1, 0, imp or "")


def _one(es, details):
    """The lab days es made the first of them, listing every lab event any does (said for them all once counted)."""
    first = es[0]
    ds = [details[str(e["id"])] for e in es]
    ids = list({str(i): i for d in ds for i in d["ids"]}.values())
    details[str(first["id"])] = {**{k: v for d in reversed(ds) for k, v in d.items()}, "ids": ids}
    first["t"] = min((e["t"] for e in es if isinstance(e.get("t"), str)), default=first.get("t"))
    if len({str(e.get("src")) for e in es}) > 1:   # (no one source's, as pdf_labs says a day of two)
        first.pop("src", None)
    titles = [e.get("title") if isinstance(e.get("title"), str) else "" for e in es]
    if common.LAB_DAY_COUNTED.match(titles[0]) and len({common.LAB_DAY_COUNTED.sub("", x) for x in titles}) > 1:
        first["title"] = common.lab_day_title(0)   # (one lab's name isn't both's)
    subs = [e["sub"] for e in es if isinstance(e.get("sub"), str) and e["sub"]]
    first["sub"] = common.lab_day_sub(list(dict.fromkeys(subs)))   # (where a lab event doesn't say its order)


def _links(data, moves):
    """The export's document links to a lab day made one with others, to that one: two of a document's are one, linked
    where either was."""
    links = data.get("docLinks")
    if not isinstance(links, list):
        return
    out, at = [], {}
    for x in links:
        rec = x.get("rec") if isinstance(x, dict) else None
        key = rec.get("key") if isinstance(rec, dict) and rec.get("type") == "event" else None
        if isinstance(key, str) and key in moves:
            x = {**x, "rec": {**rec, "key": moves[key]}}
        if isinstance(key, str) and moves.get(key, key) in moves.values():
            k = (str(x.get("doc")), moves.get(key, key))
            if k in at:
                if x.get("state") == "linked":
                    out[at[k]] = x
                continue
            at[k] = len(out)
        out.append(x)
    data["docLinks"] = out
