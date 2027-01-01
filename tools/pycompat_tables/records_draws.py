"""records_draws: what 0.4.2's own edits.py and drawdates.py make of made-up records with lab results, corrections that
move a result to another day (result_day) or a lab day or lab event to another date, and the other corrections beside
them. A line is "apply", its scene as a JSON list of one object, then what came of it (pycompat_tables/_edits.py).

The order in which 0.4.2 marks a series' two lists is that of a set of texts, which another process gives another order:
a series' two lists are written in one order, their keys sorted.

After the scenes of the first seed come a few of two further generators, each picked by its number: those where one rule
alone changes what comes out."""
import random
from datetime import date, timedelta

from pycompat_tables import _edits
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

ACTIONS = ["hide", "rename", "date", "date", "date", "merge", "merge", "not_stay", "kind"]
NEW_DAYS = ["2026-03-05", "2026-03-07", "2026-03-08", "2026-03-09", "2026-03-10", "2026-11-01"]
NEW_TIMES = ["T00:00:00", "T02:30:00", "T09:00:00", "T23:00:00"]


def server():
    _edits.server()
    from server import crossmatch, edits
    return edits, crossmatch


def number(value):
    try:
        return float(value.lstrip("<"))
    except ValueError:
        return None


def series_of(chance, data):
    """The lab series the rows of the lab events would give, with a result no row shows now and then"""
    series = {}

    def point(name, unit, imp, t, shown, flag):
        s = series.get((name, unit, imp))
        if s is None:
            s = series[(name, unit, imp)] = {"name": name, "unit": unit, "pts": [], "txt": [], "imp": imp}
            if chance.random() < 0.2:
                s["key"] = f"made:{name}:{unit}"
            if chance.random() < 0.03:
                s["watch"] = 1
        x = number(shown)
        if x is None:
            s["txt"].append([t, shown])
        else:
            lo, hi = chance.choice([(None, None), (None, None), (3, 5), (3, 5.5)])
            s["pts"].append([t, x, lo, hi, flag, shown if chance.random() < 0.9 else "", "Made Up"])

    for e in data["events"]:
        if e["k"] != "labitem":
            continue
        for row in data["details"][str(e["id"])]["rows"]:
            if len(row) < 3 or chance.random() < 0.08:
                continue
            t = e["t"] if chance.random() < 0.85 else chance.choice([e["t"][:10], e["t"][:10] + "T09:00:00"])
            point(row[0], row[2], e.get("imp"), t, row[1], row[4] if len(row) > 4 else "")
            if chance.random() < 0.06:
                point(row[0], row[2], e.get("imp"), t, row[1], "")
    for _ in range(chance.choice([0, 0, 1, 2])):
        point(chance.choice(_edits.NAMES), "mg/dL", chance.choice([1, 2]), _edits.when(chance), "4.1", "")
    out = list(series.values())
    for s in out:
        s["pts"].sort(key=lambda p: p[0])
        s["txt"].sort(key=lambda p: p[0])
        s["n"] = len(s["pts"])
        if not s["txt"] and chance.random() < 0.7:
            del s["txt"]
    return out


def other_day(chance, edits, t):
    """A result_day correction's value for a result imported at t"""
    day = chance.choice(NEW_DAYS + [t[:10], t[:10]])
    days = (date.fromisoformat(day) - date.fromisoformat(t[:10])).days
    value = {"day": day, "days": days + (chance.choice([0, 0, 0, 1, -1]) if "Z" in t or "+" in t else 0)}
    if chance.random() < 0.08:
        value["mins"] = chance.choice([60, -60, 1440])
    if chance.random() < 0.6:
        value["was"] = {"k": "labitem", "t": t, "title": "Made Up", "value": "4.1"}
    if chance.random() < 0.03:
        value[chance.choice(["days", "day", "mins"])] = chance.choice([None, "1", 1.0, 9_999_999])
    return value


def scene(chance, edits, crossmatch):
    data = _edits.records_of(chance, lab_share=0.75)
    data["labs"] = series_of(chance, data)
    labs = [e for e in data["events"] if e["k"] in ("lab", "labitem")]
    points = [(s, field, n) for s in data["labs"] for field in ("pts", "txt") for n in range(len(s.get(field) or []))]
    made = []
    for _ in range(chance.choice([0, 1, 1, 2, 3, 5])):
        if not points:
            break
        s, field, n = chance.choice(points)
        p = s[field][n]
        value = other_day(chance, edits, str(p[0]))
        made.append([crossmatch.point_key(s, p) if chance.random() < 0.97 else "pt\x1fgone", "result_day", None, value])
        # the other results of its report go along now and then
        if chance.random() < 0.3:
            for s2, f2, n2 in points:
                if s2[f2][n2][0] == p[0] and chance.random() < 0.8:
                    made.append([crossmatch.point_key(s2, s2[f2][n2]), "result_day", None, dict(value)])
    for _ in range(chance.choice([0, 1, 2, 2, 3, 5])):
        of = dict(data, events=labs) if labs and chance.random() < 0.85 else data
        one = _edits.correction(chance, edits, of, ACTIONS)
        if one[1] == "date" and chance.random() < 0.7:
            one[3]["t"] = chance.choice(NEW_DAYS) + chance.choice(NEW_TIMES)
        made.append(one)
        # another of the same day, dated too
        if one[1] == "date" and chance.random() < 0.3:
            again = _edits.correction(chance, edits, of, ["date"])
            again[3]["t"] = one[3].get("t")
            made.append(again)
    chance.shuffle(made)
    rows = _edits.numbered(chance, made)
    for row in rows:
        if row[2] == "result_day" and row[4] is not None and chance.random() < 0.15:
            row[4]["first"] = chance.choice([row[0], 1, row[0] - 2, True])
    same = []
    if len(points) > 1 and chance.random() < 0.3:
        for _ in range(chance.choice([1, 2, 4])):
            (a, fa, na), (b, fb, nb) = chance.sample(points, 2)
            if chance.random() < 0.6:
                # a copy of one from another source
                like = [x for x in points if x[0] is not a and x[0]["name"] == a["name"] and x[1] == fa]
                if like:
                    b, fb, nb = chance.choice(like)
            ka, kb = crossmatch.keys_for(crossmatch.result_key(a, na, fa), a.get("imp"),
                                         crossmatch.result_key(b, nb, fb), b.get("imp"))
            same.append([crossmatch.pair_hash(ka, kb), ka, kb, chance.choice([0, 0, 1])])
    return {"data": data, "edits": rows, "same": same, "zone": chance.choice(_edits.SERVER_ZONES),
            "phone": chance.random() < 0.15}


def copied(chance, edits, crossmatch):
    """A report from two sources, one of them hidden, then the other dated: the hidden copies go along"""
    events, details, labs = [], {}, []
    eid = 1
    names = chance.sample(_edits.NAMES, chance.choice([1, 2]))
    times = [chance.choice(_edits.DAYS) + chance.choice(_edits.TIMES) for _ in names]
    for imp in (1, 2):
        rows = [[n, "4.1", "mg/dL", "", ""] for n in names]
        t = times[0]
        events.append({"id": eid, "k": "labitem", "imp": imp, "t": t, "title": "Panel", "key": f"made:item:{imp}"})
        details[str(eid)] = {"type": "lab", "rows": rows}
        events.append({"id": eid + 1, "k": "lab", "imp": imp, "t": t, "title": f"{len(rows)} lab results", "key": f"made:day:{imp}"})
        details[str(eid + 1)] = {"type": "labday", "ids": [eid]}
        for n in names:
            lo, hi = chance.choice([(None, None), (3, 5), (3, 5), (3, 5.5)])
            labs.append({"name": n, "unit": "mg/dL", "imp": imp, "n": 1, "pts": [[t, 4.1, lo, hi, "", "4.1"]]})
        eid += 2
    data = {"events": events, "details": details, "labs": labs, "costs": [], "imports": {}}
    made = [["made:day:2" if chance.random() < 0.6 else "made:item:2", "hide", None, {"only": chance.random() < 0.5}],
            [chance.choice(["made:day:1", "made:item:1"]), "date", None, {"t": chance.choice(NEW_DAYS) + "T09:00:00"}]]
    if chance.random() < 0.3:
        made.reverse()
    if chance.random() < 0.3:
        made.append([crossmatch.point_key(labs[-1], labs[-1]["pts"][0]), "result_day", None,
                     other_day(chance, edits, times[0])])
    same = []
    if chance.random() < 0.3:
        a, b = labs[0], labs[len(names)]
        ka, kb = crossmatch.keys_for(crossmatch.result_key(a, 0), 1, crossmatch.result_key(b, 0), 2)
        same = [[crossmatch.pair_hash(ka, kb), ka, kb, chance.choice([0, 1])]]
    return {"data": data, "edits": _edits.numbered(chance, made), "same": same,
            "zone": chance.choice(_edits.SERVER_ZONES), "phone": False}


def dense(chance, edits, crossmatch):
    """Lab days and lab events merged and dated over each other, with results moved between them"""
    data = _edits.records_of(chance, lab_share=1.0)
    data["labs"] = series_of(chance, data)
    labs = [e for e in data["events"] if e["k"] in ("lab", "labitem")]
    of = dict(data, events=labs or data["events"])
    points = [(s, field, n) for s in data["labs"] for field in ("pts", "txt") for n in range(len(s.get(field) or []))]
    made = []
    for _ in range(chance.choice([0, 1, 2, 3, 4, 6])):
        if points:
            s, field, n = chance.choice(points)
            p = s[field][n]
            made.append([crossmatch.point_key(s, p), "result_day", None, other_day(chance, edits, str(p[0]))])
    for _ in range(chance.choice([2, 3, 4, 6, 8])):
        one = _edits.correction(chance, edits, of, ["date", "date", "merge", "merge", "merge", "hide"])
        if one[1] == "date" and chance.random() < 0.8:
            one[3]["t"] = chance.choice(NEW_DAYS[:5] + _edits.DAYS) + chance.choice(NEW_TIMES)
        made.append(one)
    chance.shuffle(made)
    rows = _edits.numbered(chance, made)
    for row in rows:
        if row[2] == "result_day" and row[4] is not None and chance.random() < 0.3:
            row[4]["first"] = chance.choice([row[0], 1, row[0] - 2, True])
    return {"data": data, "edits": rows, "same": [], "zone": chance.choice(_edits.SERVER_ZONES), "phone": False}


def reports(chance, edits, crossmatch):
    """Reports of one or two days from several sources, some hidden, dated, merged and their results moved"""
    events, details, labs, series = [], {}, [], {}
    eid = 1
    names = chance.sample(_edits.NAMES, chance.choice([1, 2]))
    times = [chance.choice(_edits.DAYS) + chance.choice(_edits.TIMES) for _ in range(2)]
    imps = chance.choice([[1, 2], [1, 2], [1, 1], [1, 2, 3]])
    keys = []
    for n, imp in enumerate(imps):
        for when in times[:chance.choice([1, 1, 2])]:
            t = when if chance.random() < 0.9 else when[:10] + chance.choice(_edits.TIMES)
            rows = [[name, "4.1", "mg/dL", "", ""] for name in names]
            events.append({"id": eid, "k": "labitem", "imp": imp, "t": t, "title": "Panel", "key": f"made:item:{eid}"})
            details[str(eid)] = {"type": "lab", "rows": rows}
            events.append({"id": eid + 1, "k": "lab", "imp": imp, "t": t, "title": f"{len(rows)} lab results",
                           "key": f"made:day:{eid}"})
            details[str(eid + 1)] = {"type": "labday", "ids": [eid]}
            keys += [f"made:item:{eid}", f"made:day:{eid}"]
            for name in names:
                lo, hi = chance.choice([(None, None), (3, 5), (3, 5), (3, 5.5)])
                s = series.setdefault((name, imp), {"name": name, "unit": "mg/dL", "imp": imp, "pts": []})
                s["pts"].append([t, 4.1, lo, hi, "", "4.1"])
            eid += 2
    labs = list(series.values())
    for s in labs:
        s["pts"].sort(key=lambda p: p[0])
        s["n"] = len(s["pts"])
    data = {"events": events, "details": details, "labs": labs, "costs": [], "imports": {}}
    made = []
    for _ in range(chance.choice([1, 1, 2, 3])):
        made.append([chance.choice(keys), "hide", None, {"only": chance.random() < 0.5}])
    for _ in range(chance.choice([1, 1, 2, 3])):
        made.append([chance.choice(keys), "date", None, {"t": chance.choice(NEW_DAYS) + chance.choice(NEW_TIMES)}])
    if chance.random() < 0.3:
        made.append([chance.choice(keys), "merge", chance.choice(keys), {}])
    points = [(s, n) for s in labs for n in range(len(s["pts"]))]
    for _ in range(chance.choice([0, 0, 1, 2])):
        s, n = chance.choice(points)
        made.append([crossmatch.point_key(s, s["pts"][n]), "result_day", None,
                     other_day(chance, edits, str(s["pts"][n][0]))])
    chance.shuffle(made)
    return {"data": data, "edits": _edits.numbered(chance, made), "same": [],
            "zone": chance.choice(_edits.SERVER_ZONES), "phone": False}


def sorted_marks(said):
    for s in said["data"].get("labs") or []:
        for name in ("editedDay", "onDraw"):
            if name in s:
                # put back in this order, whichever the set gave first
                s[name] = dict(sorted(s.pop(name).items()))
    # what a date moved along is listed in the order of a set, which says nothing
    for edit in said["data"].get("edits") or []:
        if edit.get("ids"):
            edit["ids"] = sorted(edit["ids"])
    return said


def lines():
    edits, crossmatch = server()
    chance = random.Random(SEED)
    for n in range(COUNT):
        s = copied(chance, edits, crossmatch) if n % 8 == 0 else scene(chance, edits, crossmatch)
        yield line("apply", [s], sorted_marks(_edits.run(s)))
    for make, seed, numbers in FOUND:
        chance = random.Random(seed)
        for n in range(max(numbers) + 1):
            s = make(chance, edits, crossmatch)
            if n in numbers:
                yield line("apply", [s], sorted_marks(_edits.run(s)))


SEED, COUNT = "records_draws", 240

# of each further generator, the scenes where one rule alone changes what comes out
FOUND = [
    (dense, "dense_search", {31, 339, 904, 1159, 1603, 1791, 2049, 2213, 2218, 2276, 2385, 2408, 2565, 2782, 2926, 3288, 3578, 3782,
             3802, 3829, 3857, 4037, 4385, 4390}),
    (reports, "reports_search", {5299, 5485, 5764}),
]
