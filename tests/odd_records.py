"""Records with every field of server/kinds.py's table, for the tests that put a value of another kind in each: made up.

  whole()              a data.json with one record or more of each kind, every field of the table holding what it says
  places(data)         [path] of each value of it the table says the kind of, () of nothing: ("events", 3, "sub")
  put(data, path, v)   a copy of data with v at path
  spread(v)            whole() with a copy of a record more for each of its places, which holds v there: (data, how many)
  odd(v)               whole() with every field of every record holding v, but what says which kind of record it is; and
                       what the app adds to one of its own (OWN)
  ODD                  values of another kind than most fields hold, by a name"""
import copy

from server import kinds

ODD = {"a number": 5, "an object": {"a": 1}, "a text": "x", "a list": [1], "true": True, "a list of an object": [{"a": 1}]}
OWN = {"events": ("folded",), "details": ("same", "rowsFrom"), "labs": ("same", "apart", "unlisted", "uc", "conv", "out")}
KINDS = {"lab": "labday", "labitem": "result", "imaging": "result", "study": "result", "procedure": "result", "immunization": "immunization",
         "visit": "visit", "stay": "stay", "med": "med", "rx": "med", "document": "file", "letter": "letter", "message": "conversation",
         "appt_msg": "conversation", "auto_msg": "conversation", "claim": "claim"}   # event kind -> its details' type
SAID = {"t": "2026-03-02T09:00:00", "end": "2026-03-02T10:00:00", "d": "2026-03-02", "date": "2026-03-02", "time": "2026-03-02T09:00:00",
        "day": "2026-03-02", "discharge": "2026-03-04", "lastResult": "2026-03-03", "url": None, "ext": "pdf", "start": "2026-03-02T09:00:00",
        "updated": "2026-03-02T09:00:00+00:00", "tz": "UTC", "flag": "H", "insurer": "Example Health Plan", "edge": "<", "wave": False}


def _filled(kind, name, n):
    """A value of the kind, every field of it filled. n: a number to tell records apart by."""
    if isinstance(kind, kinds.Items):
        return [_filled(kind.of, name, n)] if isinstance(kind.of, (kinds.Items, kinds.Row, kinds.Fields, kinds.Kind)) else []
    if isinstance(kind, kinds.Row):
        return [_filled(k, c, n) for c, k in kind.cells]
    if isinstance(kind, kinds.Named):
        return {"text": _filled(kind.of, name, n)}
    if isinstance(kind, kinds.Fields):
        return {k: _filled(x, k, n) for k, x in kind.fields.items()}
    if name in SAID:
        return SAID[name]
    if isinstance(kind, kinds.Key):
        return f"test:{name}/{n}"
    if isinstance(kind, kinds.Any) or kind in (kinds.NUMBER, kinds.COUNT, kinds.MEASURE):
        return 7
    return 0 if kind is kinds.FLAG else f"{name} text"


def _details(type_, n):
    fields = kinds.DETAIL.by.get(type_, kinds.DETAIL.fields)
    return {**{k: _filled(x, k, n) for k, x in fields.items()}, "type": type_}


def whole():
    """See above."""
    events, details, costs = [], {}, []
    for n, (k, type_) in enumerate(KINDS.items(), start=1):
        events.append({**_filled(kinds.EVENT, "event", n), "id": n, "imp": 1, "k": k, "title": f"{k} title {n}", **({"hidden": 1} if k == "labitem" else {})})
        details[str(n)] = {**_details(type_, n), **({"ids": [2]} if type_ == "labday" else {})}
        if k in ("claim", "rx"):
            costs.append({**_filled(kinds.COST, "cost", n), "id": n})
    costs.append({**_filled(kinds.COST, "cost", 90), "id": None})   # (one of no event)
    labs = [{**_filled(kinds.SERIES, "series", n), "imp": 1, "name": f"Test {n}", "same": {}, "apart": {}, "unlisted": {}, "onDraw": {}}
            for n in range(1, 4)]
    meta = {k: _filled(x, k, 1) for k, x in kinds.META.fields.items()}
    watch = _filled(kinds.WATCH, "watch", 1)
    kept = [f for f in watch["metrics"][0]]
    watch["metrics"] = [{**{k: watch["metrics"][0][k] for k in kept}, "key": key, "name": key, "group": "Activity", "typed": []}
                        for key in ("steps", "weight", "hr_avg", "sleep_h", "glucose_avg", "distance")]
    watch["ecg"][0]["type"] = "ecg"
    return {"events": events, "details": details, "labs": labs, "costs": costs, "imports": {"1": {"format": "csv"}}, **meta, "watch": watch}


def _walk(kind, v, at):
    yield at
    if isinstance(kind, kinds.Items):
        for i, x in enumerate(v):
            yield from _walk(kind.of, x, (*at, i))
    elif isinstance(kind, kinds.Row):
        for i, (x, (_, k)) in enumerate(zip(v, kind.cells)):
            yield from _walk(k, x, (*at, i))
    elif isinstance(kind, kinds.Named):
        for k, x in v.items():
            yield from _walk(kind.of, x, (*at, k))
    elif isinstance(kind, kinds.Fields):
        for k, x in v.items():
            if k in kind.of(v):
                yield from _walk(kind.of(v)[k], x, (*at, k))


def places(data):
    """See above."""
    parts = ((("events",), kinds.EVENT, enumerate(data["events"])), (("details",), kinds.DETAIL, data["details"].items()),
             (("labs",), kinds.SERIES, enumerate(data["labs"])), (("costs",), kinds.COST, enumerate(data["costs"])),
             ((), kinds.META, ()), (("watch",), kinds.WATCH, ()))
    out = []
    for at, kind, each in parts:
        if at in ((), ("watch",)):
            v = data["watch"] if at else {k: x for k, x in data.items() if k in kinds.META.fields}
            out += [p for p in _walk(kind, v, at) if len(p) > len(at)]
        for k, x in each:
            out += [p for p in _walk(kind, x, (*at, k)) if len(p) > 2]
    return out


def put(data, path, v):
    """See above."""
    out = copy.deepcopy(data)
    _set(out, path, v)
    return out


def spread(v):
    """See above. The lists' own places (all the problems being a text) aren't among them: put() is for those."""
    data = whole()
    out, n, last = copy.deepcopy(data), 0, max(e["id"] for e in data["events"])
    lists = {("problems",), ("upcoming",), ("familyHistory",), ("milestones",), ("clinicWeights",), ("outOfPocket", "payments"),
             *(("watch", k) for k, x in data["watch"].items() if isinstance(x, list))}
    for path in places(data):
        top = path[:2] if path[:2] in lists else path[:1]
        if path[0] in ("events", "details"):
            e = data["events"][path[1] if path[0] == "events" else int(path[1]) - 1]
            if path[2] == "id":
                continue
            last += 1
            e, d = {**copy.deepcopy(e), "id": last, "key": f"test:event/{last}", "title": f"{e['title']} {last}"}, copy.deepcopy(data["details"][str(e["id"])])
            _set(e if path[0] == "events" else d, path[2:], v)
            out["events"].append(e)
            out["details"][str(last)] = d
        elif path[0] in ("labs", "costs") or top in lists and len(path) > len(top) + 1:
            x = data
            for k in (*top, path[len(top)]):
                x = x[k]
            x, to = copy.deepcopy(x), out
            for k in top:
                to = to[k]
            if isinstance(x, dict):
                x.update({k: f"test:{n}" for k in ("key",) if k in x}, **({"id": None} if path[0] == "costs" else {}))
            _set(x, path[len(top) + 1:], v)
            to.append(x)
        else:
            continue
        n += 1
    return out, n


def odd(v):
    """See above."""
    data = whole()
    for e in data["events"]:
        e.update({k: copy.deepcopy(v) for k in (*e, *OWN["events"]) if k not in ("id", "k", "imp", "key")})
        d = data["details"][str(e["id"])]
        d.update({k: copy.deepcopy(v) for k in (*d, *OWN["details"]) if k != "type"})
    for x in (*data["labs"], *data["costs"], *data["problems"], *data["upcoming"], *data["familyHistory"], *data["milestones"],
              *data["outOfPocket"]["payments"]):
        x.update({k: copy.deepcopy(v) for k in x if k not in ("id", "key", "imp", "pts")})
    for s in data["labs"]:
        s.update({k: copy.deepcopy(v) for k in OWN["labs"]})
        s["pts"] = [[copy.deepcopy(v)] * len(s["pts"][0]), *s["pts"]]
    data["clinicWeights"] = [[copy.deepcopy(v)] * 3]
    return data


def _set(x, path, v):
    for k in path[:-1]:
        x = x[k]
    x[path[-1]] = copy.deepcopy(v)
