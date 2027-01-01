"""records_edits: what 0.4.2's own edits.py makes of made-up records and corrections of them: hide, rename, date,
not_stay, kind, merge and kind_rule, each corrected record found by its key and what it held. A line is "apply", its
scene as a JSON list of one object, then what came of it (pycompat_tables/_edits.py)."""
import random

from pycompat_tables import _edits
from pycompat_tables._labs import line

CRATE = "records"
UNICODE = "15.0.0"

# "nonesuch" is an action no server knows
ACTIONS = ["hide", "hide", "rename", "rename", "date", "not_stay", "kind", "kind", "merge", "merge", "merge", "merge",
           "kind_rule", "nonesuch"]


def scene(chance, edits):
    data = _edits.records_of(chance)
    made = [_edits.correction(chance, edits, data, ACTIONS) for _ in range(chance.choice([0, 1, 2, 3, 5, 8]))]
    if made and chance.random() < 0.15:
        made.append(chance.choice(made))
    # the dates of lab days and lab events are records_draws'
    labs = {k for e in data["events"] if e["k"] in ("lab", "labitem") for k in edits.keys_of(e)}
    made = [m for m in made if not (m[1] == "date" and m[0] in labs)]
    return {"data": data, "edits": _edits.numbered(chance, made), "zone": chance.choice(_edits.SERVER_ZONES),
            "phone": chance.random() < 0.15}


def arranged(edits):
    """Scenes no random one is sure to make"""
    def of(events, details, made, costs=(), phone=False):
        rows = [[n, t, a, o, v, 1, 1794744000 + n] for n, (t, a, o, v) in enumerate(made, 1)]
        data = {"events": events, "details": details, "labs": [], "costs": list(costs), "imports": {}}
        return {"data": data, "edits": rows, "zone": "UTC", "phone": phone}

    def visit(eid, t="2026-03-08T09:00:00", key=None, kind="visit", **more):
        return {"id": eid, "k": kind, "t": t, "title": "Office visit", **({"key": key} if key else {}), **more}

    def item(eid, *names):
        return ({"id": eid, "k": "labitem", "t": "2026-03-08", "key": "fhir:labitem:2026-03-08", "title": "Panel"},
                {"rows": [[name, "4.1", "mg/dL"] for name in names]})

    # two records of one key, each with its own correction by what it holds
    (a, da), (b, db) = item(1, "ALT"), item(2, "AST  (SGOT)")
    yield of([a, b], {"1": da, "2": db}, [("fhir:labitem:2026-03-08", "hide", None, {"holds": ["test:alt"]}),
                                          ("fhir:labitem:2026-03-08", "rename", None, {"title": "Mine", "holds": ["test:ast (sgot)"]})])
    # one that fails on what it finds is listed, and the rest go on
    stay = visit(1, "2026-03-07T20:00:00Z", "made:stay", "stay", end="2026-03-08T23:59:00")
    yield of([stay, visit(2, key="made:two")], {"1": {"type": "stay"}},
             [("made:stay", "date", None, {"t": "9999-12-31T23:59:00"}), ("made:two", "rename", None, {"title": "Still done"})])
    # a chain of merges, its Costs rows and its lab days
    events = [visit(1, key="a"), visit(2, key="b"), visit(3, key="c"), visit(4, key="d")]
    costs = [{"id": 3, "billed": 5, "paid": None}, {"id": 2, "billed": None, "paid": 1}, {"id": 4, "billed": 9, "paid": 2},
             {"id": 1, "billed": 0}]
    for made in ([("b", "merge", "c", {}), ("a", "merge", "b", {}), ("d", "merge", "a", {})],
                 [("a", "merge", "b", {}), ("c", "merge", "d", {}), ("a", "merge", "c", {})],
                 [("a", "merge", "b", {}), ("a", "merge", "b", {}), ("b", "merge", "c", {})]):
        yield of([dict(e) for e in events], {}, made, costs, phone=made[0][0] == "b")
    # a date moves an end that has parts of a second, which the moved one is written without
    long = visit(1, "2026-03-08T09:00:00.250000", "a", end="2026-03-08T10:00:00.750000")
    yield of([long], {}, [("a", "date", None, {"t": "2026-03-10T08:00:00"})])
    # two entries of one file that is no document of this profile
    files = {str(i): {"type": "file", "url": "/made/elsewhere"} for i in (1, 2)}
    yield of([visit(1, key="a"), visit(2, key="b")], files, [("a", "merge", "b", {})])
    # a subtitle that came from another entry keeps that one's time through a second merge
    noted = visit(2, key="b", sub="Dr. Made Up", sub_t="2026-03-01T00:00:00")
    yield of([visit(1, key="a"), noted], {}, [("a", "merge", "b", {})])
    # a contact moved to contacts keeps its note
    yield of([visit(1, key="a", kind="contact")], {"1": {"type": "visit", "note": edits.encounters.VISIT_NOTE}},
             [("a", "kind", None, {"k": "contact"})])
    # a stay that wasn't one loses its end
    yield of([visit(1, key="a", kind="stay", end="2026-03-09T12:00:00")], {"1": {"type": "stay"}},
             [("a", "not_stay", None, {})])
    # a rule leaves alone what was moved to a category on its own
    yield of([visit(1, key="a"), visit(2, key="b", kind="procedure")], {},
             [("a", "kind", None, {"k": "procedure"}),
              ("rule", "kind_rule", None, {"title": "Office visit", "source": None, "from": "procedure", "k": "imaging"})])
    # two Costs rows of one event: a merged-in one fills the first
    twice = [{"id": 1, "billed": 1}, {"id": 1, "paid": 2}, {"id": 2, "billed": 3, "paid": 4}]
    yield of([visit(1, key="a"), visit(2, key="b")], {}, [("a", "merge", "b", {})], twice)
    # two merged in with Costs rows into one with none make one row
    yield of([visit(1, key="a"), visit(2, key="b"), visit(3, key="c")], {},
             [("a", "merge", "b", {}), ("a", "merge", "c", {})], [{"id": 2, "billed": 3}, {"id": 3, "paid": 4}])
    # a value that is an empty list is exported as one with nothing in it
    yield of([visit(1, key="a")], {}, [("a", "hide", None, [])])
    # a merged-in entry leaves what a later correction finds by what is held
    one = {"type": "lab", "rows": [["ALT", "4.1", "mg/dL"]]}
    two = {"type": "lab", "rows": [["AST", "2", "mg/dL"]]}

    def lab(eid, key, kind="labitem", **more):
        return {"id": eid, "k": kind, "t": "2026-03-08", "key": key, "title": "Panel", **more}

    yield of([lab(1, "k"), lab(2, "k"), lab(3, "z")], {"1": one, "2": two},
             [("k", "merge", "k", {"holds": ["test:alt"], "other_holds": ["test:ast"]}),
              ("z", "merge", "k", {"other_holds": ["test:ast"]})])
    # a lab day that lists a merged-in entry still holds its rows, through a second merge, and no others
    glu = {"type": "lab", "rows": [["GLU", "5", "mg/dL"]]}
    keyed = {"type": "lab", "rows": [["AST", "2", "mg/dL"], ["CRP", "1", "mg/L"]], "keys": ["made:row:2", None]}
    events = [lab(1, "i1"), lab(2, "i2"), lab(3, "i3"), lab(4, "i4")]
    days = [lab(11, "d1", "lab"), lab(12, "d2", "lab"), lab(13, "d3", "lab"), lab(14, "d4", "lab")]
    details = {"1": one, "2": keyed, "3": glu, "4": {"type": "lab", "rows": []}}
    details.update({str(10 + n): {"type": "labday", "ids": [n]} for n in (1, 2, 3, 4)})
    for held in (["made:row:2"], ["test:crp"], ["test:glu"], ["test:alt"]):
        for day in ("d1", "d2"):
            yield of([dict(e) for e in events + days], dict(details),
                     [("i1", "merge", "i2", {}), ("i3", "merge", "i1", {}),
                      ("d4", "merge", day, {"other_holds": held})])
    # a lab day hidden hides the lab event it lists, merged into another or not: its rows are still said
    yield of([dict(e) for e in events[:2] + days[:2]], dict(details), [("d2", "hide", None, {}), ("i1", "merge", "i2", {})])
    # a lab day merged in whose lab events are all hidden is hidden with them
    yield of([dict(e) for e in events[:2] + days[:2]], dict(details), [("i2", "hide", None, {}), ("d1", "merge", "d2", {})])
    # whether a merged-in lab day's lab events are all hidden is seen once the rules have moved them
    yield of([dict(e) for e in events[:2] + days[:3]], {**details, "13": {"type": "labday", "ids": [1]}},
             [("d3", "hide", None, {}), ("d1", "merge", "d2", {}),
              ("rule", "kind_rule", None, {"title": "Panel", "from": "labitem", "k": "document"})])
    yield of([dict(e) for e in events[:2] + days[:3]], {**details, "12": {"type": "labday", "ids": [1]},
                                                       "13": {"type": "labday", "ids": [1]}},
             [("d3", "hide", None, {}), ("d1", "merge", "d2", {}),
              ("rule", "kind_rule", None, {"title": "Panel", "from": "labitem", "k": "document"})])
    # a merged-in entry with a file keeps where its own rows came from
    held = {"type": "file", "url": "/api/documents/1/file", "rows": [["ALT", "4.1", "mg/dL"]]}
    yield of([lab(1, "a"), lab(2, "b"), lab(3, "c")], {"1": dict(held), "2": dict(held), "3": dict(one)},
             [("b", "merge", "c", {}), ("a", "merge", "b", {})])
    # a lab day's ids written as numbers with a point are the entries' own
    for made in ([("i1", "hide", None, {})], [("d1", "merge", "d2", {})]):
        yield of([dict(e) for e in events[:2] + days[:2]],
                 {"1": one, "2": two, "11": {"type": "labday", "ids": [1.0]}, "12": {"type": "labday", "ids": [2.0, 1]}}, made)
    # an empty value reads as one with nothing in it
    for empty in (0, "", False):
        yield of([visit(1, key="a"), visit(2, key="b")], {},
                 [("a", "rename", None, empty), ("a", "date", None, empty), ("a", "kind", None, empty),
                  ("a", "merge", "b", empty)])


def lines():
    edits = _edits.server()[0]
    chance = random.Random("records_edits")
    scenes = list(arranged(edits)) + [scene(chance, edits) for _ in range(COUNT)]
    for s in scenes:
        yield line("apply", [s], _edits.run(s))


COUNT = 380
