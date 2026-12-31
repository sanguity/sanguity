"""Body and activity: the watch summary (watch_store.load), the same as the page is given it (weights' units, heart rate
zones, the person's own targets: main.profile_watch, which also adds "received"), cycle records as the page and the exports have them, and a child's
growth percentiles with the growth tables (and a hash of them) and without them (as where www/js/growth-lms.json isn't
there). A child's case fails where the tables can't be read. Nothing where there is no watch data, no birth date and no
cycle tracking."""
import copy, hashlib, json

import canon

NAME = "body"


def _growth(c):
    """Each weight and height, and each BMI from them, on the growth charts (measures.bmi's own pieces)."""
    from server import growth, measures, person
    P = c.person
    found = [(day, "weight", kg) for day, kg, _ in measures._weights(c)]
    found += [(h["date"], "height", h["cm"]) for h in P["heights"]]
    found += [(day, "bmi", person.bmi(kg, "kg", h["cm"])) for day, kg, _ in measures._weights(c)
              if (h := person.height_on(P["heights"], day))]
    rows = []
    for day, measure, value in sorted(found, key=lambda r: (r[0], r[1])):
        age = growth.age(day, P)
        pct = growth.pct(growth.tables(), measure, P["sex"], age["days"], value) if age else None
        rows.append({"day": day, "measure": measure, "value": value, "age": age, "pct": pct,
                     "text": growth.pct_text(pct)})
    return {"rows": rows, "bmi": measures.bmi(c, lambda day: True, None)}


def record(run):
    from server import cycle_tracking, growth, hrzones, measures, records, settings, targets, units, watch_store
    db, pid, uid = run.db, run.pid, run.uid
    left = []
    watch = watch_store.load(db, pid, left)
    have = settings.stored(db, "profile", pid)
    cycle = cycle_tracking.status(db, pid, "owner")
    if watch is None and not have.get("person.birthDate") and not (cycle["on"] or cycle_tracking.imported(db, pid)):
        return None
    body = records.served(db, pid)
    data = json.loads(body) if body else {}
    page = copy.deepcopy(watch)
    if page is not None:
        units.annotate_watch(page)
        hrzones.annotate(page, have.get("person.birthDate") or "", have.get("person.maxHr") or 0)
        targets.annotate(page, have.get("person.targets") or {})
    out = {"watch": watch, "left": left, "page": page,
           "cycle": {"status": cycle, "summary": cycle_tracking.summary_rows(db, pid, data, "2000-01-01", None),
                     "export": cycle_tracking.for_export(db, pid)},
           "tables": None, "growth": None, "without tables": None}
    c = measures.context(db, pid, data, settings.merged(db, pid, uid))
    if c.person["birthDate"]:
        out["growth"] = _growth(c)
        if (tables := growth.tables()) is not None:
            out["tables"] = hashlib.sha256(canon.dumps(tables).encode("ascii")).hexdigest()
        elif any(r["age"] for r in out["growth"]["rows"]):
            raise RuntimeError("the growth tables can't be read")
        kept = dict(growth._T)
        growth._T["t"] = None
        try:
            out["without tables"] = _growth(c)
        finally:
            growth._T.clear()
            growth._T.update(kept)
    return out
