"""records_series: the charts server/series.py draws of made-up pages, for the Rust that draws them. One page a line,
ASCII JSON, a tab, then what Python draws of it as JSON. A page is what series._make takes: the records page's data, the
ids each series' labs were saved as, the person's settings, their time zone and the imports new to them."""
import json, os, random, sys, zoneinfo

CRATE = "records"
SEED, SCENES, DRAWS = 20270102, 90, 160

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

NAMES = ["Glucose", "Hemoglobin", "White blood cells", "Body temperature", "Weight", "Cholesterol, total", "TSH", "Sodium"]
UNITS = {"Glucose": ["mg/dL", "mmol/L", "mg/dl", ""], "Hemoglobin": ["g/dL", "g/L", "mmol/L"],
         "White blood cells": ["10*3/uL", "x10E3/uL", "10*9/L", "/uL"], "Body temperature": ["Cel", "[degF]", "degC"],
         "Weight": ["kg", "[lb_av]", "lb"], "Cholesterol, total": ["mg/dL", "mmol/L", "g/L"], "TSH": ["m[IU]/L", "uIU/mL", None],
         "Sodium": ["mmol/L", "meq/L"]}
PANELS = ["CBC", "METABOLIC PANEL", "Lipid panel", "Vitals", "", None]
TEXTS = ["", "", "", "<{v}", "{v}", "{c}", "> = {v}", "1,250", "{v} Cel", "{v} g/dL", "37 [degF]", "0.50", "1.2E+2", "≤{v}"]
TIMES = ["2026-03-02", "2026-03-02T08:30:00Z", "2026-03-02T23:30:00-05:00", "2026-03-03T00:10:00+13:00",
         "2026-03-08T02:30:00", "2026-11-01T01:30:00", "2026-06-10T12:00:00", "Mar 2, 2026 11:30 PM", "3/2/2026",
         "2025", "sample 5", "2026-03-02T00:00:00Z"]
ZONES = ["UTC", "America/New_York", "Pacific/Auckland", "Asia/Kathmandu"]
FLAGS = ["", "", "", "H", "L", "HH", "Panic low", "A", "Critical", "see note", "high", None]


def _num(r, around):
    return r.choice([None, around, round(around * r.uniform(0.5, 1.5), 2), int(around), 0])


def scene(r):
    labs, ids = [], []
    for i in range(r.randrange(1, 7)):
        name = r.choice(NAMES[:r.choice([2, 4, 8])])
        unit = r.choice(UNITS[name])
        around = r.choice([0.5, 5, 5.55, 14, 98.6, 180, 1250, 0.000002])
        s = {"name": name, "unit": unit, "imp": r.randrange(1, 5)}
        if r.random() < 0.6:
            s["panel"] = r.choice(PANELS)
        if r.random() < 0.3:
            s["key"] = r.choice(["loinc:2345-7|x", "loinc:718-7", "local:1", "loinc:", 7])
        if r.random() < 0.2:
            s["loinc"] = r.choice(["2345-7", "  ", "", 718])
        if r.random() < 0.05:
            s["watch"] = True
        if r.random() < 0.15:
            s["unitAlias"] = r.choice(["mg/dL", "g/dL", "mmol/L"])
        pts = []
        for _ in range(r.choice([0, 1, 1, 2, 3, 5])):
            if pts and r.random() < 0.2:
                pts.append(list(r.choice(pts)))
                continue
            v = _num(r, around)
            v = around if v is None else v
            text = r.choice(TEXTS).format(v=v, c=str(v).replace(".", ","))
            p = [r.choice(TIMES[:r.choice([3, 12])]), v, _num(r, around * 0.8), _num(r, around * 1.2), r.choice(FLAGS), text,
                 r.choice([None, "lab"]), r.choice(["", "", "", "<", ">", "<>"])]
            pts.append(p[:r.choice([2, 4, 6, 8, 8, 8])])
        s["pts"] = pts
        txt = [[r.choice(TIMES), r.choice(["Negative", " Trace  of ", "trace of", "", None, 5])] for _ in range(r.choice([0, 0, 1, 3]))]
        if txt or r.random() < 0.5:
            s["txt"] = txt
        flags = {str(n): {"flag": r.choice(["H", "A", ""]), "range": r.choice(["", "Negative"]), "unknown": r.choice([0, 1]),
                          "other": r.choice([0, 0, 1])} for n in range(len(txt)) if r.random() < 0.4}
        if flags:
            s["txtFlags"] = flags
        same = {str(n): [{"imp": r.randrange(1, 7)} for _ in range(r.choice([1, 2]))] for n in range(len(pts)) if r.random() < 0.15}
        if same:
            s["same"] = same
        apart = {str(n): r.randrange(2) for n in range(len(pts)) if r.random() < 0.15}
        if apart:
            s["apart"] = apart
        hidden = {k: 1 for k in [*map(str, range(len(pts))), *(f"t{n}" for n in range(len(txt)))] if r.random() < 0.1}
        if hidden:
            s["unlisted"] = hidden
        labs.append(s)
        ids.append([[name, r.choice(["", "2345-7"]), unit or "", r.choice(["fhir", "ccda", ""])]
                    for _ in range(r.choice([1, 1, 1, 2]))])
    events, details, n = [], {}, 0
    for _ in range(r.choice([0, 0, 3, 8])):
        n += 1
        e = {"id": n, "k": r.choice(["lab", "lab", "labitem", "visit"]), "t": r.choice(TIMES), "imp": r.randrange(1, 5)}
        if r.random() < 0.5:
            e["folded"] = [[r.randrange(1, 5), r.choice(TIMES), r.sample(NAMES[:4], r.choice([0, 1, 2]))]
                           for _ in range(r.choice([1, 2]))] + ([[1, "2026"]] if r.random() < 0.2 else [])
        events.append(e)
    for e in events:
        if r.random() < 0.7:
            details[str(e["id"])] = {"type": r.choice(["labday", "labday", "labday", "result"]),
                                     "ids": [r.randrange(1, n + 2) for _ in range(r.choice([0, 1, 2, 4]))]}
    edits = [{"found": r.choice([True, True, False]), "action": r.choice(["date", "merge", "hide"]),
              "ids": [r.randrange(1, n + 1) for _ in range(r.choice([1, 2, 3]))]} for _ in range(r.choice([0, 1, 2]) if n else 0)]
    imports = {"1": {"label": "Health records file"}, "2": {"label": "Lab report", "name": "North clinic"},
               "3": {"label": "Lab report", "name": ""}, "4": {"label": "", "name": "Archive"}, "5": {"label": "Health records file"}}
    nicknames = {k: v for k, v in (("Glucose", "Sugar"), ("Hemoglobin", "  "), ("TSH", "White Blood Cells!"), ("Sodium", "Sodium"),
                                   ("Weight", 3)) if r.random() < 0.3}
    shown = {k: v for k, v in (("White blood cells", "white blood-cells"), ("Glucose", "Blood sugar"), ("Sodium", " "),
                               ("Hemoglobin", "Haemoglobin")) if r.random() < 0.5}
    rows = [{"lab": r.choice([name, name.upper() + " "]), "unit": r.choice(UNITS[name]) or "x", "sex": r.choice(["any", "female", "male"]),
             "ageFrom": r.choice([None, 18, 60]), "ageTo": r.choice([None, 59, 130]), "low": r.choice([None, 1, 4.5]),
             "high": r.choice([None, 100, 200.5])} for name in r.choices(NAMES[:4], k=r.choice([0, 3, 12]))]
    cfg = {"units": {"lab": r.choice(["reported", "si", "conventional"]), "weight": r.choice(["reported", "kg", "lb"]),
                     "temperature": r.choice(["reported", "F", "C"]), "height": "reported"},
           "labNicknames": nicknames, "ranges.overrides": rows,
           "person.birthDate": r.choice(["", "1950-06-01", "2010-03-03"]), "person.sex": r.choice(["", "female", "male"])}
    data = {"imports": imports, "events": events, "details": details, "labs": labs, "edits": edits, "labNames": shown}
    return {"data": data, "ids": ids, "cfg": cfg, "zone": r.choice(ZONES), "new": r.sample(range(1, 6), r.choice([0, 2]))}


def draw(r):
    """A page of lab days moved or merged by hand, small: which day each result's draw was put on."""
    days = ["2026-03-02T08:00:00Z", "2026-03-02T09:00:00Z", "2026-03-02T11:00:00Z", "2026-03-03T08:00:00Z",
            "2026-03-04T08:00:00Z"]
    imports = [1, 1, 2, 1.0, 1.5, True, "1", None]
    names = ["Glucose", "TSH"]
    labs, ids = [], []
    for name in r.choice([names, names, ["Glucose"]]):
        imp = r.choice(imports[:3] + [imports[r.randrange(len(imports))]])
        labs.append({"name": name, "unit": "mg/dL", "imp": imp,
                     "pts": [[t, 5, None, None, "", ""] for t in r.sample(days, r.choice([1, 2, 3]))]})
        ids.append([[name, "", "mg/dL", ""]])
    events, details = [], {}
    results = range(1, r.choice([2, 3, 4]))
    for n in results:
        e = {"id": n, "k": "result", "t": r.choice(days), "imp": r.choice(imports)}
        if r.random() < 0.6:
            e["folded"] = [[r.choice(imports), r.choice(days), r.sample(names, r.choice([0, 1, 2]))]
                           for _ in range(r.choice([1, 2, 3]))]
        events.append(e)
    labdays = range(10, 10 + r.choice([1, 2, 3, 4]))
    for n in labdays:
        events.append({"id": n, "k": r.choice(["lab"] * 5 + ["labitem"]), "t": r.choice(days), "imp": 1})
        details[str(n)] = {"type": r.choice(["labday"] * 5 + ["result"]),
                           "ids": [r.choice([*results, *results, 99]) for _ in range(r.choice([1, 2, 3]))]}
    edits = [{"found": r.choice([True, True, True, False]), "action": r.choice(["date", "date", "merge", "hide"]),
              "ids": [r.choice(labdays) for _ in range(r.choice([1, 2]))]} for _ in range(r.choice([1, 1, 2]))]
    data = {"imports": {"1": {"label": "Lab report"}}, "events": events, "details": details, "labs": labs,
            "edits": edits, "labNames": {}}
    cfg = {"units": {"lab": "reported", "weight": "reported", "temperature": "reported", "height": "reported"},
           "labNicknames": {}, "ranges.overrides": [], "person.birthDate": "", "person.sex": ""}
    return {"data": data, "ids": ids, "cfg": cfg, "zone": "UTC", "new": []}


def _page(series, events=(), details=(), edits=(), units="reported", rows=()):
    """A page written out: series as (name, results, more fields)."""
    labs = [{"name": name, "unit": "mg/dL", "imp": 1, "pts": pts, **more} for name, pts, more in series]
    data = {"imports": {"1": {"label": "Lab report"}, "2": {"label": "Scan"}}, "events": list(events), "details": dict(details), "labs": labs,
            "edits": list(edits), "labNames": {}}
    cfg = {"units": {"lab": units, "weight": "reported", "temperature": "reported", "height": "reported"},
           "labNicknames": {}, "ranges.overrides": list(rows), "person.birthDate": "", "person.sex": ""}
    ids = [[[s["name"], "", "mg/dL", ""]] for s in labs]
    return {"data": data, "ids": ids, "cfg": cfg, "zone": "UTC", "new": []}


def _day_page(results, labdays, edited):
    """One result an hour of 2 March, the events they are drawn from (hour) and the lab days that list them (day,
    ids), those at `edited` merged by hand."""
    at = lambda day, hour: f"2026-03-{day:02}T{hour:02}:00:00Z"
    events = [{"id": n, "k": "result", "t": at(2, hour), "imp": 1} for n, hour in results[0]]
    events += [{"id": n, "k": "lab", "t": at(day, 12), "imp": 1} for n, (day, _) in labdays.items()]
    details = {str(n): {"type": "labday", "ids": ids} for n, (_, ids) in labdays.items()}
    pts = [[at(2, hour), 5, None, None, "", ""] for hour in results[1]]
    return _page([("Glucose", pts, {})], events, details, [{"found": True, "action": "merge", "ids": edited}])


def written():
    """Pages that tell one rule of the drawing from its neighbours"""
    # of two events at one instant the one listed on its own day
    yield _day_page((((1, 8), (2, 8)), (8,)), {10: (4, [1]), 11: (2, [2])}, [10])
    # of two events as near, one before and one after, the one listed on its own day
    yield _day_page((((1, 8), (2, 10)), (9,)), {10: (2, [1]), 11: (4, [2])}, [11])
    # an event merged on its own day and on another tells that the merges moved something
    yield _day_page((((1, 8), (2, 11)), (8, 11)), {10: (2, [1]), 11: (3, [1]), 12: (4, [2])}, [10, 11])
    # a range from the settings is not the report's, said under a converted result
    row = {"lab": "Glucose", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 70, "high": 99}
    at = "2026-03-02T08:00:00Z"
    yield _page([("Glucose", [[at, 180, None, None, "", ""]], {})], units="si", rows=[row])
    # one result from two imports, printed with other spaces and with only one flag critical
    yield _page([("Glucose", [[at, 5, 1, 3, "H", "5"]], {}), ("Glucose", [[at, 5, 1, 3, "Panic high", " 5 "]], {"imp": 2})])
    # a printed bound without a range of the report's takes no edge from the settings' range
    high = {**row, "low": None}
    yield _page([("Glucose", [[at, 180, None, None, "", "", None, "<"]], {})], rows=[high])
    # a number printed with a sign after it keeps it
    yield _page([("Glucose", [[at, 5, None, None, "", "5 %"]], {})])
    yield _page([("Glucose", [], {"txt": [[at, "Trace  of"]], "unlisted": {"t0": 1}}),
                 ("Glucose", [], {"txt": [[at, "Trace of"]]})])
    yield from _codes_and_units()
    yield from _copies()
    yield from _joins(at)
    yield from _draws()


def _codes_and_units():
    """A code read from a key, and a value printed with a unit, a bound or a flag"""
    at = "2026-03-02T08:00:00Z"
    printed = lambda v, text: [at, v, None, None, "", text]
    yield _page([("Glucose", [[at, 5, None, None, "", ""]], {"key": "loinc:12_3|x"})])
    for v, text in ((37, "37 degrees C"), (37, "37 5"), (37, "37 -x"), (37, "37.00000000000001 Cel"), (37.0389, "<36 Cel")):
        yield _page([("Glucose", [printed(v, text)], {})])
    # an empty alias is none
    yield _page([("Glucose", [[at, 90, None, None, "", ""]], {"unitAlias": ""})], units="si")
    yield _page([("Glucose", [printed(5, "<1,250")], {})], units="si")
    yield _page([("Glucose", [], {"txt": [[at, "one"], [at, "two"]], "txtFlags": {"0": {"flag": "  "}, "1": {"flag": "h"}}})])
    # an alias with an offset is still converted (no unit has one: the conversion is given, not worked out)
    page = _page([("Glucose", [printed(5, "5")], {"unit": "x", "unitAlias": "y"})], units="si")
    page["data"]["labs"][0]["conv"] = {"si": ["z", 1, 2]}
    yield {**page, "annotated": True}


def _copies():
    """Results that came twice, and what keeps two from being one"""
    at = lambda hour: f"2026-03-02T{hour:02}:00:00Z"
    row = {"lab": "Glucose", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 70, "high": 99}
    # by low, by high, by flag, by a limit's edge, and by whose the range is
    one = [[at(1), 5, 1, 3], [at(2), 5, 1, 3], [at(3), 2, 1, 3, "H"], [at(4), 5, None, 3, "", "", None, "<"], [at(5), 180, 70, 99]]
    two = [[at(1), 5, 2, 3], [at(2), 5, 1, 4], [at(3), 2, 1, 3, ""], [at(4), 5, None, 3], [at(5), 180]]
    yield _page([("Glucose", one, {}), ("Glucose", two, {"imp": 2})], rows=[row])
    yield _page([("Glucose", [[at(1), 0.0]], {}), ("Glucose", [[at(1), -0.0]], {"imp": 2})])
    # the copy whose draw nobody moved says where both are
    events = [{"id": 1, "k": "result", "t": at(8), "imp": 1}, {"id": 2, "k": "lab", "t": "2026-03-04T08:00:00Z", "imp": 1}]
    yield _page([("Glucose", [[at(8), 5]], {}), ("Glucose", [[at(8), 5]], {"imp": 2})], events,
                {"2": {"type": "labday", "ids": [1]}}, [{"found": True, "action": "merge", "ids": [2]}])


def _joins(at):
    """Which series a series in another unit is put in, and the key of one that has none of its own"""
    # a first series with no unit is not the one joined to
    yield _page([("Glucose", [[at, 5]], {"unit": None}), ("Glucose", [[at, 90]], {}), ("Glucose", [[at, 1]], {"unit": "g/L"})])
    # nor one in another unit than the join is to (the first in mg/dL has no time that can be read)
    yield _page([("Glucose", [["sample 5", 90]], {}), ("Glucose", [[at, 5]], {"unit": "mmol/L"}),
                 ("Glucose", [[at, 1]], {"unit": "g/L"})])
    # (both orders: which of two keys is the lesser is by their hashes)
    for first, second in (("a", "b"), ("b", "a")):
        page = _page([("Glucose", [[at, 5]], {}), ("Glucose", [[at, 6]], {"imp": 2}), ("Hemoglobin", [[at, 7]], {})])
        key = lambda code: ["Glucose", code, "mg/dL", ""]
        page["ids"] = [[key(first)], [key(second)], [["Hemoglobin", "", "mg/dL", ""], key("a"), key("b")]]
        yield page


def _draws():
    # of two draws as near, one before and one after, both on other days, the first listed (on the later day)
    for first, second in ((1, 2), (2, 1)):
        yield _day_page((((1, 7), (2, 9)), (8,)), {10: (5, [first]), 11: (4, [second])}, [10, 11])


def _plain(v):
    if hasattr(v, "_asdict"):
        return {k: _plain(x) for k, x in v._asdict().items()}
    return [_plain(x) for x in v] if isinstance(v, (list, tuple)) else v


def pages(seed, count, make=scene, ready=()):
    """(the page as a line holds it, what Python draws of it), count of them"""
    from server import series, units
    r, here = random.Random(seed), os.environ.get("TZ")
    # (a time typed with AM or PM is read by the machine's zone)
    os.environ["TZ"] = "Pacific/Auckland"
    series.time.tzset()
    try:
        for page in [*ready] or (make(r) for _ in range(count)):
            if not page.get("annotated"):
                units.annotate(page["data"])
            given = json.dumps(page, separators=(",", ":"))
            page = json.loads(given)
            cfg = page["cfg"]
            # (as settings.merged gives them; a line holds each by its dotted key, as the Rust takes it)
            merged = {"units": cfg["units"], "labNicknames": cfg["labNicknames"],
                      "ranges": {"overrides": cfg["ranges.overrides"]},
                      "person": {"birthDate": cfg["person.birthDate"], "sex": cfg["person.sex"]}}
            drawn = series._make(page["data"], merged, frozenset(page["new"]),
                                 series._Zone(zoneinfo.ZoneInfo(page["zone"])), page["ids"])
            yield given, _plain(drawn)
    finally:
        if here is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = here
        series.time.tzset()


def lines():
    made = [*pages(SEED, SCENES), *pages(SEED, DRAWS, draw), *pages(SEED, 0, ready=written())]
    return [given + "\t" + json.dumps(drawn, separators=(",", ":")) for given, drawn in made]
