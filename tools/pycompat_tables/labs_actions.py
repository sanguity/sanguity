"""What a person does to a profile's lab names, same results, units and columns, one thing after another, on made-up
records: each step asked of 0.4.2's own routes and modules (routes_labmaps.py, routes_same.py, routes_look.py, labmap.py,
unitchoices.py, csvmap.py, export.py), and what it was answered and changed in the tables.

A line is [given, said]: given {"phone", "rows", "steps"} and "unread", the matches whose target is there but can't be
opened (null in what is said of them; a step refused for one is answered 500), said one [answer, changed] a step, changed [table, id, the row
after, or null where it is gone], with the records' and the matches' revisions as the tables "rev" and "maps_rev"."""
import base64, contextlib, json, os, random, sqlite3, sys, time, types
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CRATE = "actions"
AT = int(datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp())
MADE = 1794000000
TABLES = ("labmaps", "labmap_changes", "same_results", "unit_choices", "csv_maps", "activity")
SEALED = {"source", "target", "value", "a_key", "b_key", "mapping", "detail", "body", "meta"}
READ = {"source", "value", "mapping", "detail"}

NAMES = ["Made sugar", "Made  sugar", "Glucose", "Glucose, Blood", "ALT", "ALT (SGPT)", "Hgb", "Hemoglobin", "Made\u00e9um, Free",
         "Creatinine (Urine)", "Vitamin B", "Vitamin"]
CODES = {"Glucose": "2345-7", "ALT": "1742-6", "Hemoglobin": "718-7", "Creatinine (Urine)": "2160-0", "Made\u00e9um, Free": " 1111-1 "}
UNITS = ["mg/dL", "mg/dL", "mg/dL", "mmol/L", "arb'U/mL", "MG/DL", "g/dL", "", "mg per dL"]
FORMATS = ["csv", "fhir", "sanguity", "manual"]
DAYS = ["2026-01-04T09:00:00", "2026-01-05", "2026-02-10T08:00:00Z", "2026-02-10T12:00:00"]
HEADERS = [["Date", "Test", "Result", "Unit"], ["date ", "TEST", "Result", "Unit"], ["When", "What", "How much"], ["x" * 200, "b", "c"],
           ["x" * 230, "b", "c"], ["\u65e5", "\u9805\u76ee", "\u5024"], ["Date", "Test", "Result", ""]]
COLUMNS = [{"0": "date", "1": "test", "2": "value"}, {"0": "date", "1": "test", "2": "value"}, {"2": "date", "1": "test", "0": "value"},
           {"0": "date", "1": "test", "2": "value", "3": "unit"}, {"0": "date", "1": "date", "2": "value"}, {"0": "date"}, {},
           {"0": "date", "1": "test", "9": "value"}, {"0": "date", "1": "test", "2": "colour"}, {"0": "date", "1": "test", "two": "value"}]


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import main   # noqa: F401 - first: the routes are read by it
    from server import (atrest, clock, config, crossmatch, crypto, csvmap, db as dbm, export, labmap, look, records,
                        routes_labmaps, routes_look, routes_same, unitchoices)
    return types.SimpleNamespace(**{k: v for k, v in locals().items()})


# ---------------------------------------------------------------- what is there

def a_series(r, n, imp, name=None, unit=None):
    name = name or r.choice(NAMES)
    s = {"name": name, "unit": r.choice(UNITS) if unit is None else unit, "panel": r.choice(["Made panel"] * 5 + ["Vitals"])}
    if r.random() < .5 and name in CODES:
        s["loinc"] = CODES[name]
    if r.random() < .6:
        s["key"] = r.choice([f"loinc:{s['loinc']}" if "loinc" in s else f"name:{name.lower()}", f"made:{n}", f"loinc:{CODES.get(name, '9999-9')}|g/L"])
    if r.random() < .25:
        s["reported"] = r.choice([*NAMES, "", "Made-sugar"])
    if r.random() < .12:
        s["src_fmt"] = r.choice(["csv", ""])
    if r.random() < .2:
        s["txt"] = [[r.choice(DAYS), "Trace", "", ""] for _ in range(r.randint(0, 2))]
    points = [[r.choice(DAYS), v, None, None, "", r.choice(["", str(v)]), "Made Lab"] for v in (r.choice([5, 5.5, 90, 101]) for _ in range(r.randint(0, 3)))]
    return {"id": n, "profile_id": 2 if imp == 4 else 1, "import_id": imp, "body": s, "key_hash": None}, points


def rows_of(s, r):
    """The tables' rows at the start: three imports of the profile's and one of another, their labs, and some matches"""
    imports = [{"id": i, "profile_id": 2 if i == 4 else 1, "at": MADE + i, "origin": "upload", "format": r.choice(FORMATS), "meta": {},
                "synced": None, "connection_id": None, "note": None, "name": None, "created_by": None} for i in (1, 2, 3, 4)]
    series, results = [], []
    for n in range(1, r.randint(4, 9)):
        one, points = a_series(r, n, r.choice([1, 1, 2, 2, 3, 4]))
        series.append(one)
        results += [{"id": len(results) + k, "profile_id": one["profile_id"], "import_id": one["import_id"], "series_id": n, "body": p}
                    for k, p in enumerate(points, 1)]
    for _ in range(r.choice([0, 1, 2])):   # one sent again by another import, a result each way
        of = r.choice(series)
        n, imp = len(series) + 1, r.choice([1, 2, 3])
        series.append({**of, "id": n, "profile_id": 1, "import_id": imp, "body": {**of["body"], **({"key": f"made:{n}"} if r.random() < .6 else {})}})
        points = [x["body"] for x in results if x["series_id"] == of["id"]] or [[DAYS[0], 5, None, None, "", "", ""]]
        results += [{"id": len(results) + k, "profile_id": 1, "import_id": imp, "series_id": n, "body": p} for k, p in enumerate(points, 1)]
    if r.random() < .5:   # a test in units of no kin
        for unit in r.sample(["mg/dL", "arb'U/mL", "mmol/L", "mg per dL"], 3):
            n, imp, name = len(series) + 1, r.choice([1, 2, 3]), r.choice(["Madeglobin", "Madeglobin", "Madeglobin", "Otherglobin"])
            series.append({"id": n, "profile_id": 1, "import_id": imp, "body": {"name": name, "unit": unit}, "key_hash": None})
            results.append({"id": len(results) + 1, "profile_id": 1, "import_id": imp, "series_id": n, "body": [DAYS[0], 5, None, None, "", "", ""]})
    maps, seen = [], set()
    for _ in range(r.randint(0, 4)):
        of = r.choice(series)
        owner = r.choice([1, 1, None, 2])
        b, fmt = of["body"], imports[of["import_id"] - 1]["format"]
        ident = (fmt, b.get("reported") or b["name"], b["unit"], s.labmap.series_loinc(b))
        key = s.labmap.lookup(*ident, owner)
        # one a review made may have filed the series already, before its name as reported was kept beside it
        target = r.choice([None, r.choice(NAMES), b["name"]])
        if r.random() < .25 and "reported" not in b:
            ident = (fmt, "Made before", b["unit"], s.labmap.series_loinc(b))
            key, target = s.labmap.lookup(*ident, owner), b["name"]
        if key in seen:
            continue
        seen.add(key)
        changed = r.random() < .3
        maps.append({"id": len(maps) + 1, "lookup": key, "importer": fmt, "source": {"name": ident[1], "unit": ident[2], "loinc": ident[3] or r.choice(["", None])},
                     "target": target, "created_by": r.choice([2, None]), "created_name": "editor", "created": MADE,
                     "changed_by": 3 if changed else None, "changed_name": "admin" if changed else None, "changed": MADE + 5 if changed else None,
                     # one for every profile has its import's number only where an admin changed it before matches had a profile
                     "import_id": of["import_id"] if owner == of["profile_id"] or owner is None and changed else None, "used": r.choice([None, None, MADE]),
                     "checked": r.choice([None, MADE]), "profile_id": owner})
    return {"imports": imports, "series": series, "results": results, "labmaps": maps}


# ---------------------------------------------------------------- what is done

def spelled(r, name):
    return r.choice([name, name, name, f"  {name} ", name.replace(" ", "  ")])[:120]


def an_export(r, s, db):
    """An export's corrections, now and then with one that can't be loaded"""
    odd = lambda good, *bad: r.choice(bad) if r.random() < .015 else good   # noqa: E731
    at, by = lambda: r.choice([MADE, 0, -1, None, True, 253370764800, 253370764799]), lambda: r.choice(["someone", " ", "", None, "x" * 201, 5])   # noqa: E731
    have = [(json.loads(s.crypto.dec(b)), f) for b, f in db.execute("SELECT s.body, i.format FROM series s JOIN imports i ON i.id=s.import_id WHERE s.profile_id=1")]
    out = {}
    if r.random() < .7:
        out["labmaps"] = []
        for _ in range(r.randint(1, 3)):
            b, f = r.choice(have) if have and r.random() < .6 else ({"name": r.choice(NAMES), "unit": r.choice(UNITS)}, r.choice(FORMATS))
            out["labmaps"].append(odd({"importer": odd(f, "", "x" * 81, 5), "name": odd(b.get("reported") or b["name"], " ", None, "x" * 4001), "unit": odd(b["unit"], None, 0, "x" * 201, 5),
                                       "loinc": odd(s.labmap.series_loinc(b), None, "x" * 81, []), "target": r.choice([None, r.choice(NAMES), odd("x" * 120, "x" * 121, " ", 7)]),
                                       "checked": r.choice([True, False, None, 1, ""]), "at": at(), "by": by()}, "word", None))
    if r.random() < .7:
        out["refiled"] = []
        for _ in range(r.randint(1, 3)):
            b = r.choice(have)[0] if have and r.random() < .8 else {"name": "Made sugar", "unit": ""}
            out["refiled"].append(odd({"key": odd(b.get("key"), " ", 5, "x" * 4001), "name": odd(b["name"], None), "unit": odd(b["unit"], None, 5), "as": odd(r.choice(NAMES), None, "x" * 121)}, 5))
    if r.random() < .5:
        keys = ["pt\x1fa", "pt\x1fb", "pt\x1fc"]
        out["same"] = [odd({"a": odd(r.choice(keys), " ", 5, "x" * 4001), "b": odd(r.choice(keys), None, ""), "same": odd(r.random() < .5, None, 1),
                            "value": odd(r.choice([{"sides": [{"name": "Made"}]}, {}, None, {"by": "before", "sides": []}]), [1], "x"), "at": at(), "by": by()}, 7)
                       for _ in range(r.randint(1, 3))]
    if r.random() < .5:
        out["columns"] = [odd({"headers": odd(r.choice(HEADERS[:4]), [], None, "x", [5], ["x"] * 501), "columns": odd(r.choice(COLUMNS[:4]), *COLUMNS[4:], None, []), "at": at(), "by": by()}, None, [])
                          for _ in range(r.randint(1, 2))]
    if r.random() < .5:
        out["units"] = [odd({"test": odd(r.choice(NAMES), " ", None), "unit": odd(r.choice(UNITS[:5]), "", " ", 5), "loinc": r.choice([None, "1111-1", " ", odd("x" * 40, "x" * 41, 5)]),
                             "choice": odd(r.choice(["apart", "alias"]), "other", None), "to_unit": odd("mg/dL", "", None), "at": at(), "by": by()}, "x") for _ in range(r.randint(1, 3))]
    for k in list(out):
        if r.random() < .03:
            out[k] = r.choice([{}, {"a": 1}, "", "ab", []])
    return {"corrections": out} if r.random() < .97 else r.choice([{}, {"corrections": None}, {"corrections": [1]}, {"corrections": {}}])


def drawn_step(r, s, db, phone):
    one = lambda sql, none=99: r.choice([x[0] for x in db.execute(sql)] * 6 + [none])   # noqa: E731
    target = lambda: r.choice([None, *(spelled(r, n) for n in charted + charted + ["No such", "x" * 120])])   # noqa: E731
    own, every = "SELECT id FROM labmaps WHERE profile_id=1", "SELECT id FROM labmaps WHERE profile_id IS NULL"
    changes = "SELECT id FROM labmap_changes WHERE profile_id=1"
    charted = [t["name"] for t in s.labmap.tests(db, 1)]
    there = [x[0] for x in db.execute("SELECT id FROM imports WHERE profile_id=1")]
    imp = lambda: r.choice(there)   # noqa: E731
    what = r.choice(("same", "same", "unsame", "load") if phone else
                    ("add",) * 5 + ("change",) * 4 + ("keep", "remove", "remove", "wait", "used", "forget", "review", "review", "every", "every", "every_remove") +
                    ("undo",) * 6 + ("every_undo",) * 2 + ("unit", "choose", "choose", "choose", "unchoose", "same", "same", "unsame", "columns", "columns", "columns", "load", "load", "refile", "gone"))
    if not there and what in ("forget", "gone", "review", "unit", "columns"):   # none is saved or undone any more
        return {"do": "wait", "days": 1}
    if what == "add":
        return {"do": what, "name": spelled(r, r.choice(charted + ["No such"])) if charted else "Made", "target": target(), "move": r.random() < .7}
    if what == "change":
        return {"do": what, "id": one(own), "target": target(), "move": r.random() < .7}
    if what in ("keep", "every"):
        mid = one(own if what == "keep" else every)
        now = db.execute("SELECT target FROM labmaps WHERE id=?", (mid,)).fetchone()
        now = s.crypto.dec(now[0]) if now and now[0] else None
        more = {"from": r.choice([None, 1, 1, 1, 2])} if what == "every" else {"move": r.random() < .5}
        keep = what == "keep" or r.random() < .3
        return {"do": what, "id": mid, "target": now if keep and r.random() < .7 else target(), "keep": keep, **more}
    if what in ("remove", "unchoose", "unsame"):
        return {"do": what, "id": one({"remove": own, "unchoose": "SELECT id FROM unit_choices WHERE profile_id=1", "unsame": "SELECT id FROM same_results WHERE profile_id=1"}[what])}
    if what == "every_remove":
        return {"do": what, "id": one(every), "from": r.choice([None, 1, 1, 1, 2])}
    if what in ("undo", "every_undo"):
        return {"do": what, "id": one(changes), **({"from": r.choice([1, 1, 1, 2])} if what == "every_undo" else {})}
    if what == "wait":
        return {"do": what, "days": r.choice([6, 8])}
    if what == "used":
        return {"do": what, "maps": [one("SELECT id FROM labmaps WHERE profile_id IS NULL OR profile_id=1")], "units": [one("SELECT id FROM unit_choices")], "columns": [one("SELECT id FROM csv_maps")]}
    if what == "forget":
        return {"do": what, "import": imp()}
    if what == "gone":
        return {"do": what, "import": imp()}
    if what == "review":
        labs = [a_series(r, n, 1)[0]["body"] for n in range(r.randint(1, 3))]
        # one asked about a name there is a match for
        for src, fmt in [(json.loads(s.crypto.dec(x[0])), x[1]) for x in db.execute("SELECT source, importer FROM labmaps WHERE profile_id=1")][:1]:
            labs[0] = {"name": src["name"], "unit": src["unit"], **({"loinc": src["loinc"]} if src["loinc"] else {})}
        listed = [{"ref": f"s:{n}", "name": x["name"], "suggestions": [], "before": r.choice([None, None, None, {"target": "ALT"}]),
                   **({"check": {"target": "ALT"}} if r.random() < .5 else {})} for n, x in enumerate(labs) if r.random() < .8]
        sent = {f"s:{n}": r.choice([None, "ALT", " glucose ", "Not offered"]) for n in range(len(labs) + 1)}
        return {"do": what, "kept": r.random() < .5, "importer": r.choice(FORMATS) if r.random() < .3 else next((x[0] for x in db.execute("SELECT importer FROM labmaps WHERE profile_id=1")), "csv"),
                "plan": {"listed": listed, "targets": [{"name": "Made sugar", "unit": ""}]}, "sent": sent, "labs": labs, "import": imp(), "by": r.choice([2, 2, 2, None])}
    if what == "unit":
        return {"do": what, "test": r.choice(NAMES[:4]), "code": r.choice([None, " ", "2345-7", " 2345-7 "]), "unit": r.choice(UNITS[:6]),
                "choice": r.choice(["apart", "alias"]), "to": "mg/dL", "import": r.choice([None, imp()]), "by": r.choice([2, 2, None])}
    if what == "choose":
        items = s.look.records_part(db, 1, 2)["units"]
        x = r.choice(items) if items and r.random() < .95 else {"ref": "0" * 32, "targets": []}
        choice = r.choice(["apart", "alias", "other"] if not x["targets"] else ["apart", "alias", "other", "other", "other"])
        to = {"target": r.choice([t["name"] for t in x["targets"]] * 5 + ["Nothing", None])} if choice == "other" else {}
        return {"do": what, "ref": x["ref"], "choice": choice, **to}
    if what == "same":
        possible = (s.records.assemble(db, 1) or {}).get("possible") or []
        return {"do": what, "ref": r.choice(possible)["ref"] if possible and r.random() < .95 else "0" * 32, "same": r.random() < .6}
    if what == "columns":
        return {"do": what, "headers": r.choice(HEADERS), "columns": r.choice(COLUMNS), "import": imp(), "from": r.choice([None, one("SELECT id FROM csv_maps")]), "by": r.choice([2, 2, None])}
    if what == "refile":
        return {"do": what}
    return {"do": what, "data": an_export(r, s, db)}


def unread_step(r, s, db):
    """One of a profile that has a match whose target can't be read: what puts no records together"""
    one = lambda sql: r.choice([x[0] for x in db.execute(sql)] * 6 + [99])   # noqa: E731
    have = [json.loads(s.crypto.dec(x[0]))["name"] for x in db.execute("SELECT body FROM series WHERE profile_id=1")]
    name, target = (lambda: spelled(r, r.choice([*have, *have, *NAMES]))), (lambda: r.choice([None, name()]))
    what = r.choice(("add",) * 5 + ("change",) * 4 + ("remove", "undo", "undo", "undo", "every", "every_remove", "every_undo", "load", "load", "refile", "wait"))
    table, of = ("labmap_changes", "profile_id=1") if "undo" in what else ("labmaps", "profile_id IS NULL" if "every" in what else "profile_id=1")
    mid = {"id": one(f"SELECT id FROM {table} WHERE {of}")}
    if what == "add":
        return {"do": what, "name": name(), "target": target(), "move": r.random() < .7}
    if what == "change":
        return {"do": what, **mid, "target": target(), "move": r.random() < .7}
    if what == "every":
        return {"do": what, **mid, "target": target(), "keep": r.random() < .2, "from": r.choice([None, 1, 1])}
    if "every" in what:
        return {"do": what, **mid, "from": 1}
    if what in ("remove", "undo"):
        return {"do": what, **mid}
    return {"do": what, **({"data": an_export(r, s, db)} if what == "load" else {"days": 8} if what == "wait" else {})}


# ---------------------------------------------------------------- cases made by hand, each of one rule

def a_lab(n, name, unit="mg/dL", imp=1, points=1, **more):
    return ({"id": n, "profile_id": 2 if imp == 4 else 1, "import_id": imp, "body": {"name": name, "unit": unit, **more}, "key_hash": None},
            [[DAYS[0], 5 + k, None, None, "", "", ""] for k in range(points)])


def a_profile(*labs, maps=(), unread=()):
    imports = [{"id": i, "profile_id": 2 if i == 4 else 1, "at": MADE + i, "origin": "upload", "format": "csv", "meta": {}, "synced": None,
                "connection_id": None, "note": None, "name": None, "created_by": None} for i in (1, 2, 3, 4)]
    results = [{"profile_id": s["profile_id"], "import_id": s["import_id"], "series_id": s["id"], "body": p} for s, points in labs for p in points]
    return {"imports": imports, "series": [s for s, _ in labs], "results": [{"id": n, **x} for n, x in enumerate(results, 1)], "labmaps": list(maps),
            **({"unread": list(unread)} if unread else {})}


def a_match(s, n, name, target, pid=1, unit="mg/dL", importer="csv", **more):
    return {"id": n, "lookup": s.labmap.lookup(importer, name, unit, "", pid), "importer": importer, "source": {"name": name, "unit": unit, "loinc": ""},
            "target": target, "created_by": 2, "created_name": "editor", "created": MADE, "changed_by": None, "changed_name": None, "changed": None,
            "import_id": None, "used": None, "checked": MADE, "profile_id": pid, **more}


def by_hand(s):
    """(rows, steps): a rule each, where drawn steps seldom meet it"""
    sugars = (a_lab(1, "Glucose"), a_lab(2, "Made sugar", points=2, imp=2))
    add = {"do": "add", "name": "Made sugar", "target": "Glucose", "move": True}
    # a match a review made filed its import's series under its target, from before the name as reported was kept beside it
    early = a_match(s, 1, "Made sugar", "Glucose", import_id=1)
    yield a_profile(a_lab(1, "Glucose"), a_lab(2, "Glucose", imp=2), a_lab(3, "ALT"), maps=[early]), [
        {"do": "change", "id": 1, "target": None, "move": True}, {"do": "undo", "id": 1}, {"do": "change", "id": 1, "target": "ALT", "move": True},
        {"do": "add", "name": "Glucose", "target": "ALT", "move": True}]
    yield a_profile(a_lab(1, "Glucose", reported="Another sugar"), a_lab(2, "ALT"), maps=[early]), [{"do": "change", "id": 1, "target": "ALT", "move": True}]
    # one kept as it is may go to a test the profile hasn't
    yield a_profile(*sugars, maps=[a_match(s, 1, "Made sugar", "Vitamin B1", checked=None)]), [{"do": "keep", "id": 1, "target": "Vitamin B1", "keep": True, "move": True}]
    yield a_profile(a_lab(1, "Made sugar"), a_lab(2, "Made  sugar", "mmol/L")), [{**add, "target": "Made sugar"}]
    # the series filed anew, each name's together
    yield a_profile(a_lab(1, "ALT"), *(a_lab(n, "Made sugar", reported=name) for n, name in ((2, "B"), (3, "A"), (4, "B"), (5, "A")))), [{**add, "target": "ALT"}]
    # an undo puts a match back whose import has gone since; and one marked as used since refuses none
    yield a_profile(*sugars, maps=[a_match(s, 1, "Made sugar", None, import_id=1)]), [
        {"do": "remove", "id": 1}, {"do": "gone", "import": 1}, {"do": "undo", "id": 1}]
    yield a_profile(*sugars), [add, {"do": "used", "maps": [1], "units": [], "columns": []}, {"do": "undo", "id": 1}, {"do": "undo", "id": 1}]
    # a match made again since is another
    yield a_profile(*sugars, maps=[a_match(s, 1, "Made sugar", "ALT")]), [{"do": "remove", "id": 1}, add, {"do": "undo", "id": 1}, {"do": "undo", "id": 2}, {"do": "undo", "id": 1}]
    # a change that filed nothing anew is forgotten after a week, one that did isn't
    yield a_profile(*sugars), [add, {**add, "target": None, "move": False}, {"do": "wait", "days": 8}, {**add, "name": "Glucose", "target": None, "move": False},
                               {"do": "undo", "id": 2}, {"do": "undo", "id": 3}, {"do": "undo", "id": 1}]
    # a target that is blank, or the name itself
    for target in (" ", "", " Made  sugar", "glucose"):
        yield a_profile(*sugars), [{**add, "target": target}]
    # every name charted under the test, each once, and a listed spelling learned since beside its lab
    yield a_profile(a_lab(1, "Made sugar", reported="Sugar"), a_lab(2, "Made sugar", reported="SUGAR "), a_lab(3, "Made  sugar", "mmol/L"), a_lab(4, "Glucose")), [add]
    yield a_profile(a_lab(1, "ALT (SGPT)"), a_lab(2, "ALT"), a_lab(3, "Glucose")), [
        {**add, "name": "ALT"}, {"do": "undo", "id": 1}, {**add, "name": "ALT (SGPT)", "target": None}, {**add, "name": "ALT", "target": "ALT"}]
    # for every profile: kept as it is, from no page, from a page of another's, and the two kinds of undo apart
    every = a_match(s, 1, "ALT (SGPT)", None, pid=None, checked=None)
    yield a_profile(a_lab(1, "ALT (SGPT)"), a_lab(2, "ALT"), maps=[every]), [
        {"do": "every", "id": 1, "target": "ALT", "keep": False, "from": 1}, {"do": "undo", "id": 1}, {"do": "every_undo", "id": 1, "from": 2},
        {"do": "every", "id": 1, "target": None, "keep": True, "from": 1}, {"do": "every", "id": 1, "target": "ALT", "keep": True, "from": None},
        {"do": "every_undo", "id": 1, "from": 1}, {"do": "every_undo", "id": 1, "from": 1}, {"do": "every_remove", "id": 1, "from": 1},
        {"do": "every_undo", "id": 2, "from": 1}, {"do": "every_remove", "id": 1, "from": None}, {"do": "every_undo", "id": 1, "from": 1}]
    yield a_profile(*sugars, maps=[a_match(s, 1, "Vitamin B6", "Vitamin B1", pid=None, checked=None)]), [{"do": "every", "id": 1, "target": "Vitamin B1", "keep": True, "from": 1}]
    # a review's choice in place of one to check, not of one checked, nor of one it wasn't shown to check
    asked = lambda check: {"do": "review", "kept": False, "importer": "csv", "labs": [{"name": "Made sugar", "unit": "mg/dL"}], "import": 2, "by": 2,   # noqa: E731
                           "plan": {"listed": [{"ref": "s:0", "name": "Made sugar", "suggestions": [], "before": None, **({"check": {"target": "ALT"}} if check else {})}],
                                    "targets": [{"name": "Glucose", "unit": ""}]}, "sent": {"s:0": "Glucose"}}
    for checked in (None, MADE):
        for check in (True, False):
            yield a_profile(*sugars, maps=[a_match(s, 1, "Made sugar", "ALT", checked=checked, used=MADE, import_id=1)]), [asked(check), {"do": "forget", "import": 2}]
    # the same result under one key from two imports, answered twice, either way round
    pair = (a_lab(1, "Glucose", key="a", imp=1), a_lab(2, "Glucose", key="a", imp=2), a_lab(3, "Glucose", key="b", imp=3))
    yield a_profile(*pair), "each pair"
    yield a_profile(*pair), "each pair on a phone"
    # and in a unit charted apart, whose series is named otherwise than its test
    yield a_profile(a_lab(1, "Madeglobin"), a_lab(2, "Madeglobin", "arb'U/mL", key="a", imp=2), a_lab(3, "Madeglobin", "arb'U/mL", key="a", imp=3)), "each pair"
    # results in words are results moved, and a lab kept as its own has its own spelling where the match is spelled otherwise
    words = [[DAYS[0], "Trace", "", ""], [DAYS[1], "None seen", "", ""]]
    yield a_profile(a_lab(1, "Glucose"), a_lab(2, "Made sugar", imp=2, txt=words)), [add, {"do": "undo", "id": 1}, {**add, "move": False}]
    yield a_profile(a_lab(1, "Glucose"), a_lab(2, "Glucose", imp=2, reported="MADE-Sugar"), maps=[a_match(s, 1, "Made sugar", "Glucose")]), [
        {"do": "change", "id": 1, "target": None, "move": True}]
    # a review whose import had nothing to add: its matches are of no import
    for kept in (True, False):
        none = {**asked(True), "kept": kept, "import": None}
        yield a_profile(*sugars), [none, {"do": "forget", "import": 1}]
        yield a_profile(*sugars, maps=[a_match(s, 1, "Made sugar", "ALT", checked=None, used=MADE, import_id=1)]), [none, {"do": "forget", "import": 1}]
    # a match whose target can't be read stands in the way of what it is for alone: another test, its own, and the one that
    # says whether a listed spelling is charted as its lab
    loaded = {"do": "load", "data": {"corrections": {"refiled": [{"key": None, "name": "Made sugar", "unit": "mg/dL", "as": "Glucose"}]}}}
    for pid in (1, None):
        for name in ("Made other", "Made sugar", "ALT (SGPT)"):
            yield a_profile(*sugars, a_lab(3, "ALT (SGPT)"), a_lab(4, "ALT"), maps=[a_match(s, 1, name, "ALT", pid=pid), a_match(s, 2, "Made second", None)], unread=[1]), [
                {**add, "name": "Glucose", "target": None}, {"do": "change", "id": 2, "target": "Glucose", "move": False},
                {"do": "undo", "id": 2}, {"do": "undo", "id": 1}, {"do": "undo", "id": 3}, add, {"do": "undo", "id": 1}, loaded, {"do": "undo", "id": 2}, {"do": "undo", "id": 1}, {"do": "change", "id": 1, "target": None, "move": True},
                {"do": "remove", "id": 1}, {"do": "every", "id": 1, "target": "ALT", "keep": False, "from": 1}, {"do": "every_remove", "id": 1, "from": None}]
    # a unit asked about again once the chart's is another, and the same choice made twice
    units = (a_lab(1, "Madeglobin", loinc="1111-1"), a_lab(2, "Madeglobin", "arb'U/mL", imp=2, loinc="1111-1"), a_lab(3, "Otherglobin", "arb'U/mL", loinc="2222-2"))
    yield a_profile(*units), "each unit"
    yield a_profile(units[0], a_lab(2, "Madeglobin", " arb'U/mL ", imp=2, loinc="1111-1"), units[2]), "each unit"   # kept without its spaces
    yield a_profile(a_lab(1, "Madeglobin"), a_lab(2, "Madeglobin", "mmol/L", imp=2)), "a unit that is none of it"
    # kept only as it is now
    yield a_profile(*sugars, maps=[a_match(s, 1, "Made sugar", None, checked=None)]), [
        {"do": "keep", "id": 1, "target": "ALT", "keep": True, "move": True}, {"do": "keep", "id": 1, "target": " ", "keep": True, "move": True}]
    apart = {"do": "unit", "test": "Madeglobin", "code": "1111-1", "unit": "arb'U/mL", "choice": "apart", "to": "mg/dL", "import": 1, "by": 2}
    yield a_profile(*units), [apart, {"do": "used", "maps": [], "units": [1], "columns": []}, {**apart, "test": "Another", "unit": "ARB'U/ML", "choice": "alias", "import": 2},
                              {**apart, "code": None}, {"do": "forget", "import": 1}, {"do": "forget", "import": 2}]
    # columns matched again in place, those offered kept or changed, and 500 of them and one more
    first = {"do": "columns", "headers": HEADERS[0], "columns": COLUMNS[0], "import": 1, "from": None, "by": 2}
    yield a_profile(*sugars), [first, {**first, "import": 2, "from": 1}, {"do": "forget", "import": 1}, {**first, "import": 2, "from": 1, "columns": COLUMNS[3]},
                               {**first, "headers": HEADERS[1], "import": 3, "from": 1}, {"do": "forget", "import": 2}, {"do": "forget", "import": 3}]
    yield a_profile(*sugars), [first, {**first, "headers": HEADERS[1], "import": 3, "from": 1}, {"do": "forget", "import": 3}]
    yield a_profile(*sugars), [{**first, "headers": [f"h{n}" for n in range(many)]} for many in (500, 501)]
    # who matched them is who did last
    yield a_profile(*sugars), [first, {**first, "import": 2, "by": None}, {**first, "import": 3}]
    # an export's, loaded twice, and its labs filed anew once they are there
    data = {"corrections": {"labmaps": [{"importer": "csv", "name": "Made sugar", "unit": "mg/dL", "loinc": "", "target": "Glucose", "checked": True, "at": MADE, "by": "someone"}],
                            "refiled": [{"key": None, "name": "Made sugar", "unit": "mg/dL", "as": "Glucose"}]}}
    yield a_profile(a_lab(1, "Glucose")), [{"do": "load", "data": data}, {"do": "load", "data": data}]
    yield a_profile(*sugars), [{"do": "load", "data": data}, {"do": "refile"}, {"do": "undo", "id": 1}, {"do": "refile"}]
    # each field of one at what it holds and one past it, of another kind, blank and not there
    good = {"labmaps": ({"importer": "csv", "name": "Made", "unit": "mg/dL", "loinc": "", "target": "ALT", "checked": True, "at": MADE, "by": "someone"},
                        {"importer": 80, "name": 4000, "unit": 200, "loinc": 80, "target": 120, "checked": 0, "at": 0, "by": 200}),
            "refiled": ({"key": "made", "name": "Made", "unit": "mg/dL", "as": "ALT"}, {"key": 4000, "name": 4000, "unit": 200, "as": 120}),
            "same": ({"a": "a", "b": "b", "same": True, "value": {"sides": []}, "at": MADE, "by": "someone"}, {"a": 4000, "b": 4000, "same": 0, "value": 0, "at": 0, "by": 200}),
            "columns": ({"headers": ["a", "b", "c"], "columns": COLUMNS[0], "at": MADE, "by": "someone"}, {"headers": 0, "columns": 0, "at": 0, "by": 200}),
            "units": ({"test": "Made", "unit": "mg/dL", "loinc": "1111-1", "choice": "apart", "to_unit": "mmol/L", "at": MADE, "by": "someone"},
                      {"test": 4096, "unit": 4096, "loinc": 40, "choice": 0, "to_unit": 4096, "at": 0, "by": 200})}
    # another of its part, so that the profile hasn't it already
    other = {"labmaps": lambda n: {"name": f"Made {n}"}, "refiled": lambda n: {}, "same": lambda n: {"b": f"b{n}"},
             "columns": lambda n: {"headers": [f"a{n}", "b", "c"]}, "units": lambda n: {"test": f"Made {n}"}}
    for part, (entry, most) in good.items():
        for key, limit in most.items():
            odd = [None, "", " ", 5, True, 0, [], {}, [1], {"a": 1}, -1, 253370764799, 253370764800, *(["y" * limit, "y" * (limit + 1)] if limit else [])]
            # a long one that is taken is written in every later line, so those end the case
            steps = [{"do": "load", "data": {"corrections": {part: [{**entry, **other[part](n), key: v}]}}} for n, v in enumerate(odd) if (part, key) not in (("labmaps", "name"), ("same", "a"))
                     or not isinstance(v, str) or len(v) != limit]
            yield a_profile(*sugars), [{"do": "load", "data": {"corrections": {part: [entry]}}}, {"do": "load", "data": {"corrections": {part: [{k: v for k, v in entry.items() if k != key}]}}}, *steps]
        if part == "units":   # a unit that says nothing of one
            yield a_profile(*sugars), [{"do": "load", "data": {"corrections": {part: [{**entry, key: "ratio"}]}}} for key in ("unit", "to_unit")]
        yield a_profile(*sugars), [{"do": "load", "data": {"corrections": {part: v}}} for v in (None, [], {}, "", "ab", {"a": 1}, [None], [5], ["x"], [entry, 5])]


# ---------------------------------------------------------------- what 0.4.2 makes of it

class Made:
    def __init__(self):
        s = self.s = server()
        s.crypto.keyring.hand_over([bytes(range(32, 64))])
        db = self.db = sqlite3.connect(":memory:", isolation_level=None, factory=s.dbm.Connection)
        db.row_factory = sqlite3.Row
        s.dbm.upgrade(db)
        db.execute("PRAGMA foreign_keys=ON")
        s.dbm.meta_set(db, "pepper", s.crypto.enc(base64.b64encode(bytes(range(32, 64))).decode()))
        s.atrest.load_pepper(db)
        for uid, name, admin in ((2, "editor", 0), (3, "admin", 1)):
            db.execute("INSERT INTO users(id, username, pw_hash, is_admin, created) VALUES (?, ?, 'made-up', ?, ?)", (uid, name, admin, MADE))

    @contextlib.contextmanager
    def held(self, phone):
        """The clock, the edition, and the answers without the records, which take long to write"""
        s, self.at = self.s, AT
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        plain, quiet = lambda db, pid, reply, status=200: reply, lambda *of, **more: None   # noqa: E731
        new = ((s.dbm, "now", lambda: self.at), (s.clock, "time", lambda: float(self.at)), (s.config, "PHONE", phone), (s.routes_same, "with_records", plain),
               (s.main, "_audit", quiet))
        old = [(m, k, getattr(m, k)) for m, k, _ in new]
        for m, k, v in new:
            setattr(m, k, v)
        try:
            yield
        finally:
            for m, k, v in old:
                setattr(m, k, v)
            os.environ.pop("TZ")
            if zone is not None:
                os.environ["TZ"] = zone
            time.tzset()

    def put(self, rows):
        s, db = self.s, self.db
        s.records.forget()
        s.look._cache.clear()
        for t in (*TABLES, "results", "series", "imports", "memberships", "profiles"):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM sqlite_sequence")
        db.execute("DELETE FROM meta WHERE k IN ('labmaps_rev', 'activity_pruned')")
        for pid in (1, 2):
            db.execute("INSERT INTO profiles(id, name, created, records_rev) VALUES (?, 'Made up', ?, 1)", (pid, MADE))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES (2, 1, 'editor'), (3, 1, 'viewer')")
        self.unread = rows.get("unread", [])
        for table, all_of in rows.items():
            for row in all_of if table != "unread" else ():
                kept = {k: v if v is None or k not in SEALED else s.crypto.enc(v if k == "target" else json.dumps(v, ensure_ascii=False, separators=(", ", ": ") if k == "source" else (",", ":")))
                        for k, v in row.items()}
                db.execute(f"INSERT INTO {table}({', '.join(kept)}) VALUES ({', '.join('?' * len(kept))})", tuple(kept.values()))
        for n in self.unread:
            db.execute("UPDATE labmaps SET target='enc:1:AAAA' WHERE id=?", (n,))

    def tables(self):
        out = {("rev", 1): self.db.execute("SELECT records_rev FROM profiles WHERE id=1").fetchone()[0], ("maps_rev", 0): self.s.labmap.rev(self.db)}
        for t in TABLES:
            for row in self.db.execute(f"SELECT * FROM {t} ORDER BY id"):
                row = dict(row)
                if t == "labmaps" and row["id"] in self.unread:
                    row["target"] = None
                opened = {k: self.s.crypto.dec(v) if k in SEALED and v else v for k, v in row.items()}
                out[t, row["id"]] = {k: json.loads(v) if k in READ and v else v for k, v in opened.items()}
        return out

    def step(self, x):
        s, db, m = self.s, self.db, self.s.routes_labmaps
        who = {"id": 2, "username": "editor", "is_admin": 0}
        admin = {"id": 3, "username": "admin", "is_admin": 1}
        request = types.SimpleNamespace(client=types.SimpleNamespace(host="127.0.0.1"))
        do, by = x["do"], who if x.get("by", 2) else None
        if do == "add":
            return m.add_profile_labmap(1, m.NewMatch(name=x["name"], target=x["target"], move=x["move"]), request, False, who, db)
        if do in ("change", "keep"):
            return m.change_profile_labmap(1, x["id"], m.OwnChange(target=x["target"], move=x["move"], keep=x.get("keep", False)), request, False, who, db)
        if do == "remove":
            return m.remove_profile_labmap(1, x["id"], request, False, who, db)
        if do == "undo":
            return m.undo_profile_labmap(1, x["id"], request, False, who, db)
        if do == "every":
            return m.change_labmap(x["id"], m.Change(target=x["target"], keep=x["keep"]), request, x["from"], admin, db)
        if do == "every_remove":
            return m.remove_labmap(x["id"], request, x["from"], admin, db)
        if do == "every_undo":
            return m.undo_labmap(x["id"], x["from"], request, admin, db)
        if do == "same":
            return s.routes_same.decide(1, s.routes_same.Decision(ref=x["ref"], same=x["same"]), request, who, db)
        if do == "unsame":
            return s.routes_same.undo(1, x["id"], request, who, db)
        if do == "choose":
            return s.routes_look.choose_unit(1, s.routes_look.UnitChoice(ref=x["ref"], choice=x["choice"], target=x.get("target")), request, who, db)
        if do == "unchoose":
            return s.routes_look.unchoose_unit(1, x["id"], request, who, db)
        with s.dbm.transaction(db):
            return self.inside(do, x, by)

    def inside(self, do, x, by):
        """What an import's save or undo, and an export's loading, does of it in their own transaction"""
        s, db = self.s, self.db
        if do == "used":
            s.labmap.used(db, x["maps"])
            s.unitchoices.used(db, x["units"])
            return s.csvmap.used(db, x["columns"])
        if do == "forget":
            return [s.labmap.forget(db, x["import"]), s.csvmap.forget(db, x["import"]), s.unitchoices.forget(db, x["import"])]
        if do == "gone":   # an import undone, without what its undo forgets
            db.execute("DELETE FROM imports WHERE id=?", (x["import"],))
            return s.records._bump(db, 1)
        if do == "review":
            data = {"labs": x["labs"]}
            if x["kept"]:
                return s.labmap.keep_review(db, 1, x["importer"], data, x["sent"], by, import_id=x["import"])
            return s.labmap.remember(db, 1, x["importer"], x["plan"], x["sent"], data, by, import_id=x["import"])
        if do == "unit":
            return s.unitchoices.write(db, 1, by, x["test"], x["code"], x["unit"], x["choice"], x["to"], import_id=x["import"])
        if do == "columns":   # (jobs._save's, a layout for each header row)
            row = db.execute("SELECT mapping FROM csv_maps WHERE id=? AND profile_id=1", (x["from"],)).fetchone()
            if row:
                kept, chosen = json.loads(s.crypto.dec(row[0])), s.csvmap.check_columns(x["headers"], x["columns"])
                if kept["headers"] == x["headers"] and {int(i): f for i, f in kept["columns"].items()} == chosen:
                    s.csvmap.used(db, [x["from"]])
                    return x["from"]
            return s.csvmap.remember(db, 1, by, x["headers"], x["columns"], x["import"])
        if do == "refile":
            s.labmap.from_export(db, 1, self.loaded)
            return None
        rev = db.execute("SELECT records_rev FROM profiles WHERE id=1").fetchone()[0]
        n = s.export.restore(db, 1, x["data"], lambda file: None, [])
        # the revision a load moves is the load's, but for that of a lab filed anew
        moved = db.execute("SELECT COUNT(*) FROM labmap_changes WHERE at=? AND created_by IS NULL", (self.at,)).fetchone()[0]
        db.execute("UPDATE profiles SET records_rev=? WHERE id=1", (rev + moved,))
        self.loaded = x["data"]
        return [n["corrections"], n["here"]]

    def steps(self, drawn):
        """What is to be done: as drawn, or each pair or unit there is, answered one way and the other"""
        if not isinstance(drawn, str):
            yield from drawn
            return
        s, db = self.s, self.db
        if drawn == "a unit that is none of it":
            x = s.look.records_part(db, 1, 2)["units"][0]
            yield {"do": "choose", "ref": x["ref"], "choice": "alias"}
            return
        if drawn == "each unit":
            ref = s.look.records_part(db, 1, 2)["units"][0]["ref"]
            for choice in ("apart", "apart", "alias"):
                yield {"do": "choose", "ref": ref, "choice": choice}
                if choice == "apart":
                    yield {"do": "unchoose", "id": db.execute("SELECT MAX(id) FROM unit_choices").fetchone()[0] or 1}
            yield {"do": "unchoose", "id": 3}
            yield {"do": "choose", "ref": ref, "choice": "other", "target": "Otherglobin"}
            yield {"do": "undo", "id": 1}
            # one that is charted apart is asked about no more
            yield {"do": "choose", "ref": ref, "choice": "apart"}
            yield {"do": "choose", "ref": ref, "choice": "alias"}
            return
        for p in s.records.assemble(db, 1)["possible"]:
            for same in (False, True):
                yield {"do": "same", "ref": p["ref"], "same": same}
                yield {"do": "unsame", "id": db.execute("SELECT MAX(id) FROM same_results").fetchone()[0] or 1}
            yield {"do": "same", "ref": p["ref"], "same": True}

    def case(self, rows, steps, phone=False):
        from fastapi import HTTPException
        s_crypto = self.s.crypto
        said, done = [], []
        self.loaded = {}
        with self.held(phone):
            self.put(rows)
            before = self.tables()
            for x in steps if callable(getattr(steps, "__next__", None)) else self.steps(steps):
                done.append(x)
                self.at += 60 + 86400 * x.get("days", 0)
                try:
                    answer = None if x["do"] == "wait" else self.step(x)
                except HTTPException as error:
                    answer = [error.status_code, error.detail]
                except s_crypto.KeyError_:
                    if not self.unread:
                        raise
                    answer = [500, "unreadable"]
                except ValueError as error:
                    answer = [400, str(error)]
                now = self.tables()
                changed = [[t, n, now.get((t, n))] for t, n in sorted({*before, *now}) if now.get((t, n)) != before.get((t, n))]
                said.append([answer, changed])
                before = now
        unread = {"unread": self.unread} if self.unread else {}
        rows = {k: v for k, v in rows.items() if k != "unread"}
        return json.dumps([{"phone": phone, **unread, "rows": rows, "steps": done}, said], separators=(",", ":"))


def drawn(made, seed, cases, steps=7):
    """Every sixth on a phone, which has the same results alone"""
    r = random.Random(seed)
    for n in range(cases):
        phone = n % 6 == 5
        yield made.case(rows_of(made.s, r), (drawn_step(r, made.s, made.db, phone) for _ in range(steps)), phone)


def drawn_unread(made, seed, cases, steps=7):
    r = random.Random(seed)
    for _ in range(cases):
        rows = rows_of(made.s, r)
        ids = [m["id"] for m in rows["labmaps"] if m["target"]]
        unread = sorted(r.sample(ids, min(len(ids), r.choice([1, 1, 2]))))
        yield made.case({**rows, "unread": unread}, (unread_step(r, made.s, made.db) for _ in range(steps)))


def lines():
    made = Made()
    for rows, steps in by_hand(made.s):
        yield made.case(rows, steps, isinstance(steps, str) and steps.endswith("phone"))
    yield from drawn(made, 1097, 80)
    yield from drawn_unread(made, 1695, 12)
