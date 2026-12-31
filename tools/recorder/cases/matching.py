"""Small made-up uploads for the matching layer: each rule of a review with a pair it matches and one it just misses,
so that every review of these cases is recorded whole. tests/test_recorder_matching.py says which pair is which."""
import copy, datetime, json, os, shutil, tempfile

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
LOINC = "http://loinc.org"
# the sanguity importer's mark of its own data
BUILT = "2026-11-01T00:00:00+00:00"


def cases(fixtures):
    return [Case(f"matching/{name}", "UTC", AT, load) for name, load in
            (("possible", _possible), ("resent", _resent), ("names", _names), ("units", _units),
             ("corrected", _corrected))]


def _upload(run, name, content, **answers):
    """One made-up file uploaded and saved, the review answered with answers (jobs.confirm's)."""
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(content)
    try:
        job = run.upload(folder, answers)
    finally:
        shutil.rmtree(folder)
    if job["state"] not in ("done", "discarded"):
        raise RuntimeError(f"an upload ended {job['state']}: {job.get('message')}")


def _data(run, labs=(), events=(), answers=None, **more):
    said = {"built": BUILT, "source": "made up", "events": list(events), "details": {}, "costs": [],
            "labs": list(labs), **more}
    _upload(run, "data.json", json.dumps(said), **(answers or {}))


def _at(day, time="09:00:00"):
    return f"2026-{day}T{time}"


def _series(key, name, *points, unit="mg/dL", **more):
    """points: (time, value as reported)."""
    out = {"key": key, "name": name, "unit": unit, "panel": "Made panel", **more}
    out["pts"] = [[t, float(v.lstrip("<")), None, None, "", v] for t, v in points]
    return out


def _event(n, key, title, k="visit", t="2025-04-01T09:00:00"):
    return {"id": n, "key": key, "t": t, "k": k, "title": title, "sub": ""}


# ---------------------------------------------------------------- possibly the same result, two sources

# name (both sides'), the value and time here, then the other source's
PAIRS = [
    ("Value kept", "10", _at("01-05"), "10", _at("01-05")),
    ("Value other", "10", _at("01-06"), "11", _at("01-06")),
    ("Minutes fifteen", "10", _at("01-07"), "10", _at("01-07", "09:15:00")),
    ("Minutes sixteen", "10", _at("01-08"), "10", _at("01-08", "09:16:00")),
    ("Offsets fifteen", "10", _at("01-09", "09:00:00-05:00"), "10", _at("01-09", "14:15:00+00:00")),
    ("Offsets sixteen", "10", _at("01-10", "09:00:00-05:00"), "10", _at("01-10", "14:16:00+00:00")),
    ("Comparator same", "<5", _at("01-11"), "<5", _at("01-11")),
    ("Comparator other", "<5", _at("01-12"), "5", _at("01-12")),
    # noon and midnight are a day alone; a minute after noon is a time
    ("Noon", "10", _at("01-13", "12:00:00"), "10", _at("01-13", "16:00:00")),
    ("Midnight", "10", _at("01-14", "00:00:00"), "10", _at("01-14", "16:00:00")),
    ("Noon passed", "10", _at("01-18", "12:01:00"), "10", _at("01-18", "16:00:00")),
    # two that are fifteen minutes apart, for a third source fifteen minutes after the second
    ("Linked", "10", _at("01-15"), "10", _at("01-15", "09:15:00")),
    ("Decided not", "10", _at("01-16"), "10", _at("01-16", "09:15:00")),
    ("Undecided", "10", _at("01-17"), "10", _at("01-17", "09:15:00")),
]
LATER = ("Linked", "Decided not", "Undecided")   # the third source's, at 09:30
# (name, code) here, (name, code) there: the same time and value
TESTS = [(("Coded one", "1111-1"), ("Coded one elsewhere", "1111-1"), _at("02-01")),
         (("Coded two", "2222-2"), ("Coded two", "3333-3"), _at("02-02"))]
# name, (value, unit) here, (value, unit) there
FACTORS = [("Factor exact", ("12.1", "g/dL"), ("121", "g/L"), _at("03-01")),
           ("Factor off", ("12.1", "g/dL"), ("122", "g/L"), _at("03-02"))]


def _sides():
    """The two sources' series."""
    here, there = [], []
    for n, (name, v, t, w, u) in enumerate(PAIRS):
        here.append(_series(f"here:{n}", name, (t, v)))
        there.append(_series(f"there:{n}", name, (u, w)))
    for n, ((a, code), (b, other), t) in enumerate(TESTS):
        here.append(_series(f"here:c{n}", a, (t, "10"), loinc=code))
        there.append(_series(f"there:c{n}", b, (t, "10"), loinc=other))
    for n, (name, (v, unit), (w, to), t) in enumerate(FACTORS):
        here.append(_series(f"here:f{n}", name, (t, v), unit=unit))
        there.append(_series(f"there:f{n}", name, (t, w), unit=to))
    return here, there


def _possible(run):
    from server import crossmatch, db as dbm
    here, there = _sides()
    _data(run, here)
    _data(run, there, answers={"same": ["m:0:0"]})   # "Value kept": the same result
    named = {s["name"]: (s, t) for s, t in zip(here, there)}
    for name, same in (("Linked", True), ("Decided not", False)):
        a, b = named[name]
        keys = (crossmatch.point_key(a, a["pts"][0]), crossmatch.point_key(b, b["pts"][0]))
        with dbm.transaction(run.db):
            crossmatch.decide(run.db, run.pid, run.uid, *keys, same, [])
    days = {name: t[:10] for name, _, t, _, _ in PAIRS}
    _data(run, [_series(f"third:{n}", name, (f"{days[name]}T09:30:00", "10")) for n, name in enumerate(LATER)])
    _data(run, there, answers={"keep": ["s:0"]})     # all of it here already, one series added anyway


# ---------------------------------------------------------------- sent again by its source

A, B = "https://a.example/fhir", "https://b.example/fhir"


def _bundle(*resources):
    return json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
        {"fullUrl": f"{server}/{r['resourceType']}/{r['id']}", "resource": r} for server, r in resources]})


def _meta(r, changed):
    return {**r, "meta": {"lastUpdated": f"{changed}T00:00:00Z"}} if changed else r


def _result(rid, code, value, day, changed=None):
    return _meta({"resourceType": "Observation", "id": rid, "status": "final",
                  "category": [{"coding": [{"code": "laboratory"}]}],
                  "code": {"coding": [{"system": LOINC, "code": code}], "text": f"Made {rid}"},
                  "effectiveDateTime": f"{day}T09:00:00Z", "valueQuantity": {"value": value, "unit": "mg/dL"}}, changed)


def _medicine(rid, name, status, changed, **more):
    return _meta({"resourceType": "MedicationRequest", "id": rid, "status": status, "intent": "order",
                  "authoredOn": "2026-01-10", "medicationCodeableConcept": {"text": name}, **more}, changed)


def _problem(rid, name, status, changed):
    return _meta({"resourceType": "Condition", "id": rid, "recordedDate": "2026-01-10", "code": {"text": name},
                  "category": [{"coding": [{"code": "problem-list-item"}]}],
                  "clinicalStatus": {"coding": [{"code": status}]}}, changed)


def _resent(run):
    first = [
        (A, _result("updated", "1001-1", 100, "2026-02-01", "2026-02-02")),
        (A, _result("older", "1002-2", 100, "2026-02-03", "2026-03-01")),
        (A, _result("unsure", "1003-3", 100, "2026-02-05")),
        (A, _result("unchanged", "1004-4", 100, "2026-02-07", "2026-02-08")),
        (A, _result("elsewhere", "1005-5", 100, "2026-02-09", "2026-02-10")),
        # (its directions are left out of the newer version, which doesn't empty them)
        (A, _medicine("newer-med", "Madeupine", "active", "2026-02-01", dosageInstruction=[{"text": "One a day"}])),
        (A, _medicine("older-med", "Fakeprol", "active", "2026-03-01")),
        (A, _medicine("other-med", "Inventol", "active", "2026-02-01")),
        (A, _problem("newer-problem", "Made-up ache", "active", "2026-02-01")),
        (A, _problem("older-problem", "Made-up itch", "active", "2026-03-01")),
    ]
    again = [
        (A, _result("updated", "1001-1", 105, "2026-02-01", "2026-04-01")),
        (A, _result("older", "1002-2", 105, "2026-02-03", "2026-01-01")),
        (A, _result("unsure", "1003-3", 105, "2026-02-05")),
        (A, _result("unchanged", "1004-4", 100, "2026-02-07", "2026-02-08")),
        (A, _medicine("newer-med", "Madeupine", "stopped", "2026-04-01")),
        (A, _medicine("older-med", "Fakeprol", "stopped", "2026-01-01")),
        (A, _problem("newer-problem", "Made-up ache", "resolved", "2026-04-01")),
        (A, _problem("older-problem", "Made-up itch", "resolved", "2026-01-01")),
    ]
    other = [   # another server's, under the same ids
        (B, _result("elsewhere", "1005-5", 105, "2026-02-09", "2026-04-01")),
        (B, _medicine("other-med", "Inventol", "stopped", "2026-04-01")),
        # the value here already, with a range none of those here has
        (B, {**_result("ranged", "1004-4", 100, "2026-02-07", "2026-02-08"),
             "referenceRange": [{"low": {"value": 70}, "high": {"value": 99}}]}),
    ]
    for sent in (first, again, other):   # (a file of one server alone: its records' keys don't name it)
        _upload(run, "bundle.json", _bundle(*sent))
    _data(run, events=[_event(1, "made:two", "Made-up visit")])
    # two records under one key, said differently: the one that's here, and another
    # (two imports' records of one key, as an export from an install that held both numbers them)
    _data(run, events=[{**_event(1, "made:two", "Made-up visit"), "imp": 1},
                       {**_event(2, "made:two", "Made-up visit, the other"), "imp": 2}])


# ---------------------------------------------------------------- series and lab names

def _text(key, name, *said):
    return {"key": key, "name": name, "unit": "", "panel": "Made panel", "pts": [], "txt": [list(x) for x in said]}


def _names(run):
    from server import db as dbm
    _data(run, [
        _series("made:hgb", "Hemoglobin", (_at("01-05"), "13"), unit="g/dL"),
        _series("made:ferritin", "Ferritin", (_at("01-05"), "40"), unit="ng/mL"),
        _series("made:glucose", "Glucose", (_at("01-06"), "100")),
        _series("made:urine", "Glucose (urine)", (_at("01-07"), "50")),
        _text("made:titer", "Made titer", (_at("01-08"), "7,5"), (_at("01-09"), "8,0")),
        _series("made:hdl", "HDL", (_at("01-10"), "55"), loinc="2085-9"),
        _series("made:alpha", "Alpha made thing", (_at("01-11"), "3"), loinc="9999-1"),
        _series("made:zorbin", "Zorbin level", (_at("01-12"), "4")),
        _series("made:vex", "Vexin", (_at("01-13"), "6")),
        _series("made:zolone", "Madeupazolone", (_at("01-14"), "7")),
    ])
    _data(run, [
        # keyed by its test's code now: found as the one saved by its name, in the same unit only
        _series("loinc:718-7", "Hemoglobin", (_at("01-05"), "13"), unit="g/dL", loinc="718-7"),
        _series("loinc:2276-4", "Ferritin", (_at("01-05"), "40"), unit="ug/L", loinc="2276-4"),
        # told apart by its specimen: the urine chart has 50; only the blood one has 100
        _series("made:urine", "Glucose (urine)", (_at("01-07"), "50"), (_at("01-06"), "100")),
        _series("made:titer", "Made titer", (_at("01-08"), "7.5"), (_at("01-09"), "8.1"), unit=""),
    ])
    _data(run, [
        _series("new:hdl", "HDL Cholesterol", (_at("02-01"), "56")),
        _series("new:hdl-molar", "HDL Cholesterol", (_at("02-02"), "1.4"), unit="mmol/L"),
        _series("new:code", "Beta made thing", (_at("02-03"), "3.1"), loinc="9999-1"),
        _series("new:other-code", "Gamma made thing", (_at("02-04"), "3.2"), loinc="9999-2"),
        _series("new:written", "Zorbin, level", (_at("02-05"), "4.1")),
        _series("new:told", "Free Madeupazolone", (_at("02-06"), "7.2")),
        _series("new:quux", "Quux A", (_at("02-07"), "6.1")),
        _series("new:checked", "Quux C", (_at("02-08"), "6.2")),
        _series("new:once", "Quux B", (_at("02-09"), "6.3")),
        _series("new:similar", "Zorbinn level", (_at("02-10"), "4.3")),
    ], answers={"labs": {"s:6": "Vexin", "s:7": "Vexin"}})
    # one of the two choices to check, as an earlier version's is
    rows = run.db.execute("SELECT id FROM labmaps WHERE profile_id=? ORDER BY id", (run.pid,)).fetchall()
    with dbm.transaction(run.db):
        run.db.execute("UPDATE labmaps SET checked=NULL WHERE id=?", (rows[-1]["id"],))
    _data(run, [
        _series("later:quux", "Quux A", (_at("03-07"), "6.4")),
        _series("later:checked", "Quux C", (_at("03-08"), "6.5")),
        _series("later:once", "Quux B", (_at("03-09"), "6.6")),
    ])


# ---------------------------------------------------------------- the unit question

def _units(run):
    _data(run, [
        _series("fhir:made|coded", "Zorbin", (_at("01-05"), "90")),
        _series("fhir:made|wibble", "Wibble", (_at("01-05"), "90")),
        _series("made:quib", "Quib", (_at("01-05"), "90")),
        _series("made:mox", "Mox", (_at("01-05"), "90")),
        _series("made:tarn", "Tarn", (_at("01-05"), "90")),
        _series("made:vex", "Vex", (_at("01-05"), "90")),
        _series("made:panelin", "Panelin", (_at("01-05"), "90")),
        _series("made:aliasin", "Aliasin", (_at("01-05"), "90"), unit="AU/mL"),
        _series("made:otherin", "Otherin", (_at("01-05"), "5"), unit="mmol/L"),       # a chart in mmol/L
    ])
    _data(run, [
        _series("fhir:made|other", "Zorbin", (_at("02-01"), "0.9"), unit="g/L"),     # another code of its source
        _series("fhir:made|wibble", "Wibble", (_at("02-01"), "0.9"), unit="g/L"),    # the same: joined, not asked
        _series("made:quib2", "QUIB", (_at("02-01"), "0.9"), unit="g/L"),            # another letter case
        _series("made:mox2", "Mox", (_at("02-01"), "0.9"), unit="g/L"),              # the same: not asked
        _series("made:tarn2", "Tarn", (_at("02-01"), "5"), unit="mmol/L"),
        _series("made:tarn3", "Tarn", (_at("02-02"), "5"), unit="mmol/L", panel="Another panel"),
        _series("made:vex2", "Vex", (_at("02-01"), "5"), unit="mmol/L"),
        _series("made:panelin2", "Panelin", (_at("02-01"), "0.9"), unit="g/L", panel="Urinalysis"),
        _series("made:aliasin2", "Aliasin", (_at("02-01"), "91"), unit="BAU/mL"),
    ], answers={"units": {"u:0": {"choice": "apart"}, "u:2": {"choice": "together"}, "u:4": {"choice": "apart"},
                          "u:6": {"choice": "apart"}, "u:7": {"choice": "apart"}, "u:8": {"choice": "alias"}}})
    # "Vex" in mmol/L was kept apart before; in another unit it is asked again. "Aliasin" in BAU/mL was said to be in
    # the chart's unit. "Splitin" is in two units within the one import
    _data(run, [
        _series("made:vex3", "Vex", (_at("03-01"), "5"), unit="mmol/L"),
        _series("made:vex4", "Vex", (_at("03-02"), "5"), unit="kIU/L"),
        _series("made:aliasin3", "Aliasin", (_at("03-01"), "92"), unit="BAU/mL"),
        _series("made:splitin", "Splitin", (_at("03-01"), "90")),
        _series("made:splitin2", "Splitin (g/L)", (_at("03-02"), "0.9"), unit="g/L"),
    ])


# ---------------------------------------------------------------- what an export corrects here

# an export's records and the corrections another one brings on them: tests/test_import_history.py's BASE and BROUGHT,
# with a second medicine and a test in two units
EVENTS = [_event(n, key, title, k, t) for n, (t, k, title, key) in enumerate((
    ("2025-04-01T09:00:00", "visit", "Annual physical (fictional)", "f:v1"),
    ("2025-04-11T09:00:00", "visit", "Follow-up (fictional)", "f:v2"),
    ("2025-04-12T09:05:00", "visit", "Clinic visit (fictional)", "f:v3"),
    ("2025-04-13T09:00:00", "visit", "First desk (fictional)", "f:v4"),
    ("2025-04-13T10:00:00", "visit", "Second desk (fictional)", "f:v5"),
    ("2025-04-15T09:00:00", "letter", "Results letter (fictional)", "f:l1"),
    ("2025-04-20", "med", "Fictionamide 10 mg tablet", "f:m1"),
    ("2025-04-20", "med", "Steadyol 5 mg tablet", "f:m2")), 1)]


def _result_of(key, name, unit, time, value, **more):
    return {"key": key, "name": name, "unit": unit, "panel": "CBC", "pts": [[time, value, 12, 16, "", str(value)]],
            **more}


LABS = [_result_of("f:hgb", "Hemoglobin", "g/dL", "2025-04-01T09:00:00", 13.5, loinc="718-7"),
        _result_of("f:hgbx", "HGB-X", "g/dL", "2025-05-01T09:00:00", 13.1),
        _result_of("f:titer-au", "Fictional titer", "AU/mL", "2025-04-01T09:00:00", 13.5),
        _result_of("f:titer-bau", "Fictional titer", "BAU/mL", "2025-04-02T09:00:00", 13.5)]


def _was(key):
    e = next(e for e in EVENTS if e["key"] == key)
    return {k: e[k] for k in ("t", "k", "title")}


def _edit(n, action, key, other=None, **value):
    was = {"was": _was(key), **({"other": _was(other)} if other else {})}
    return {"action": action, "key": key, "value": {**was, **value}, "at": 1700000000 + n,
            **({"other": other} if other else {})}


def _schedule(run, title):
    """A schedule of one dose a day for the medication so named, as made on its page."""
    from server import db as dbm, med_reminders, medications, records
    meds = medications.history(records.assemble(run.db, run.pid))
    key = next(m["key"] for m in meds if title in m["name"])
    line = med_reminders.check(run.db, run.pid, key, ["08:00"], list(med_reminders.DAYS), "2026-10-01", None, "UTC",
                               amounts=[{"n": 1, "unit": "tablet"}])
    line = med_reminders.turned_on(line, med_reminders.current(run.db, run.pid).get(key), None)
    with dbm.transaction(run.db):
        med_reminders.add(run.db, run.pid, {"id": run.uid, "username": "recorder"}, line, True)


def _corrected(run):
    from server import crossmatch, db as dbm, edits, records
    _data(run, labs=copy.deepcopy(LABS), events=copy.deepcopy(EVENTS))
    _schedule(run, "Fictionamide")
    _schedule(run, "Steadyol")   # nothing the export brings ends it
    raw = records.assemble(run.db, run.pid, raw=True)
    with dbm.transaction(run.db):   # the profile's own name for one of them, which stays
        edits.add(run.db, run.pid, run.uid, "rename", next(e["id"] for e in raw["events"] if e["key"] == "f:v2"),
                  title="Our own name")
    extra = [_event(90, "f:v9", "New visit (fictional)", t="2025-07-01T09:00:00")]

    def brought(**corrections):
        _data(run, events=copy.deepcopy(extra), **corrections)

    # medicines: a change and a supply setting of one, a new name for the other
    brought(medEntries=[{"key": "steadyol", "own": False, "dose": "2 tablets at night", "at": 6}],
            supply=[{"med": "steadyol", "name": "Steadyol", "off": True, "at": 7}],
            corrections={"edits": [_edit(5, "rename", "f:m1", title="Otheramide 5 mg tablet")]})
    rule = {"k": "contact", "from": "letter", "title": "results letter (fictional)",
            "source": edits.source_of(next(iter(raw["imports"].values()))), "label": "Fictional"}
    brought(corrections={"edits": [
        _edit(0, "hide", "f:v1"), _edit(1, "rename", "f:v2", title="Not a follow-up"),
        _edit(2, "date", "f:v3", t="2020-01-01T09:00:00"), _edit(3, "merge", "f:v4", "f:v5"),
        {"action": "kind_rule", "key": "rule:fictional", "value": rule, "at": 1700000004},
        _edit(8, "rename", "f:v4", title="First desk (fictional)")]})   # what it says already
    hgb, hgbx = (crossmatch.point_key(s, s["pts"][0]) for s in LABS[:2])
    brought(corrections={
        "same": [{"a": hgb, "b": hgbx, "same": True, "at": 1700000006}],
        "marks": [{"key": "f:v3", "value": {"hsa": "HSA"}, "at": 1700000007}],
        "units": [{"test": "Fictional titer", "unit": "BAU/mL", "loinc": None, "choice": "alias", "to_unit": "AU/mL",
                   "at": 1700000011}],
        "refiled": [{"key": "f:hgbx", "name": "HGB-X", "unit": "g/dL", "as": "Hemoglobin"}]})
