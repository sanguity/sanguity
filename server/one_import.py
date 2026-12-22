"""An export's records made ready to load as one import (#2041). An export holds every import's records as each gave them,
and loaded, by an upload (importers/sanguity.py) or the command line (profiles.import_dataset), they are one import's.
What told two imports' records apart was the import alone, and a lab day finds its results by its import and its date
(crossmatch, util-app.js labDraws): two imports' lab days of one date, loaded as they were, each counted the other's
results. So join() makes the lab days of a date one, listing the lab events of each; what the export says of either
(corrections, answers, document links, each by a record's key) says it of that one. Nothing else is joined: two
imports' records or series with one key stay two records.

A pure function of an export's data.json, which anyone can write: it reads and moves only what's in that file.
"""
import secrets

from . import edits
from .importers import common


def imp_of(v):
    """The import an exported record says it's from (its "imp"), as text to compare; None where it says none, or what no
    export says (a file made by hand can hold anything there)."""
    return str(v) if isinstance(v, int) and abs(v) < 2**63 or isinstance(v, str) else None


def _keys(e):
    """The keys an event of the file answers to (edits.keys_of), by what an import can give alone."""
    return edits.keys_of({k: e.get(k) for k in ("key", "k", "t", "title")})


def _was(e):
    return {"k": e.get("k"), "t": e.get("t"), "title": e.get("title")}


def join(data):
    """data (an export's data.json) with the lab days of each date that came from more than one import made one, in
    place. That one is the earliest import's (one with a source key first), so a later export of the same profile
    names it the same. Does nothing where the events' ids can't tell them apart (importers.check refuses those)."""
    events, details = data.get("events"), data.get("details")
    if not isinstance(events, list) or not isinstance(details, dict):
        return
    by_id = {str(e.get("id")): e for e in events if isinstance(e, dict)}
    if len(by_id) != sum(isinstance(e, dict) for e in events):
        return
    days = {}
    for e in events:
        d = details.get(str(e.get("id"))) if isinstance(e, dict) and e.get("k") == "lab" else None
        if isinstance(d, dict) and d.get("type") == "labday" and isinstance(d.get("ids"), list):
            days.setdefault(str(e.get("t") or "")[:10], []).append(e)
    groups = [sorted(es, key=_first) for es in days.values() if len({imp_of(e.get("imp")) for e in es}) > 1]
    if not groups:
        return
    of = {}   # a lab day's key -> [(its group's place, the lab day as it was, what it held)], for what the export says of it
    for g, es in enumerate(groups):
        for e in es:
            d = details[str(e["id"])]
            held = edits.holds("lab", d, lambda i: details.get(str(i)))
            for k in _keys(e):
                of.setdefault(k, []).append((g, e, held, list(d["ids"])))
    gone = set()
    for es in groups:
        _one(es, details)
        gone.update(str(e["id"]) for e in es[1:])
    common.lab_days_counted(events, details, [str(es[0]["id"]) for es in groups])
    data["events"] = [e for e in events if not (isinstance(e, dict) and str(e.get("id")) in gone)]
    for i in gone:
        details.pop(i, None)
    left = {k for e in data["events"] if isinstance(e, dict) and not any(e is es[0] for es in groups) for k in _keys(e)}
    moves = {k: _keys(groups[hits[0][0]][0])[0] for k, hits in of.items() if k not in left}
    _corrections(data, by_id, details, groups, of, moves)
    _links(data, moves)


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


def _corrections(data, by_id, details, groups, of, moves):
    """The export's corrections and answers that name a lab day made one with others, naming that one."""
    fix = data.get("corrections")
    if not isinstance(fix, dict):
        return
    if isinstance(fix.get("edits"), list):
        out = []
        for x in fix["edits"]:
            if isinstance(x, dict) and x.get("action") == "hide" and (own := _hidden(x, by_id, details, groups, of)) is not None:
                out += own
            elif (x := _moved(x, moves)) is not None:
                out.append(x)
        fix["edits"] = out
    if isinstance(fix.get("look"), list):
        fix["look"] = [y for x in fix["look"] if (y := _moved(x, moves) if isinstance(x, dict) and x.get("of") == "event" else x) is not None]


def _moved(x, moves):
    """x with its key and other key moved, or None where that leaves a lab day beside itself (two merged: one already)."""
    if not isinstance(x, dict):
        return x
    to = {f: moves[x[f]] for f in ("key", "other") if isinstance(x.get(f), str) and x[f] in moves}
    if not to:
        return x
    now = {**x, **to}
    return None if now.get("other") is not None and now.get("key") == now["other"] else now


def _hidden(x, by_id, details, groups, of):
    """A lab day hidden while another it's made one with isn't: its own lab events hidden instead, undone together, so
    what was shown stays shown; None where it's hidden with all of them, or isn't one of them."""
    value = x.get("value") if isinstance(x.get("value"), dict) else {}
    held = edits._held(value)
    hits = [h for h in of.get(x["key"], ()) if held is None or held & h[2]] if isinstance(x.get("key"), str) else []
    if not hits or all(sum(h[0] == g for h in hits) == len(groups[g]) for g in {h[0] for h in hits}):
        return None
    ids = list({str(i): None for h in hits for i in h[3]})
    items = [by_id[i] for i in ids if i in by_id and by_id[i].get("k") == "labitem"]
    batch = value.get("batch") or secrets.token_hex(8)
    out = []
    for e in items:
        rows = sorted(edits.holds("labitem", details.get(str(e["id"])), None))
        out.append({**x, "key": _keys(e)[0], "value": {**{k: v for k, v in value.items() if k != "holds"}, "was": _was(e), "batch": batch,
                                                      **({"holds": rows} if rows else {})}})
    return out or None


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
