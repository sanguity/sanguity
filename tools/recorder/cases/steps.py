"""made/steps: two imports on which each step of putting records together has something to do that no other case gives
it: a lab charted under a spelling learned since, one result twice with one report's range, a result in words its report
flags, a test in two units, an amount too large to add up, a record of no known allergies, and a medication and a
relative hidden."""
import datetime

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
WHO = "recorder"   # the account's name, as record.py makes it
DAY = "2026-10-01T09:00:00"


def cases(fixtures):
    return [Case("made/steps", "UTC", AT, _load)]


def _series(name, unit, value, low=None, high=None, **more):
    return {"name": name, "unit": unit, "panel": "Made panel", "key": f"made:{name}:{unit}",
            "pts": [] if value is None else [[DAY, value, low, high, "", "", ""]], **more}


def _records():
    rows = [["ALT (SGPT)", "20", "U/L", "7-56", ""], ["Made-up culture", "Detected", "", "Not detected", "A"]]
    first = {
        "events": [{"id": 1, "k": "labitem", "t": DAY, "title": "Made-up results", "key": "made:results"},
                   {"id": 2, "k": "med", "t": DAY, "title": "Examplol 10 mg", "key": "made:med"},
                   {"id": 3, "k": "claim", "t": DAY, "title": "Made-up claim", "key": "made:claim"}],
        "details": {"1": {"type": "labitem", "rows": rows}},
        "labs": [_series("ALT (SGPT)", "U/L", 20, 7, 56), _series("Potassium", "mmol/L", 4.1, 3.5, 5.1),
                 _series("Triglycerides", "mg/dL", 100), _series("Made-up culture", "", None, txt=[[DAY, "Detected"]])],
        "costs": [{"id": 3, "d": "2026-10-01", "billed": 1e308, "paid": 1, "owe": 0, "provider": "Made Clinic"}],
        "problems": [{"type": "Allergy", "name": "No known allergies"}],
        "familyHistory": [{"key": "made:father", "relation": "father", "conditions": [{"name": "Made-up condition"}]}]}
    second = {"events": [], "details": {}, "costs": [],
              "labs": [{**_series("ALT", "U/L", 25, 7, 56), "panel": None}, _series("Potassium", "mmol/L", 4.1),
                       _series("Triglycerides", "U/L", 30)]}
    return first, second


def _load(run):
    from server import db as dbm, family, medications, records
    db, pid = run.db, run.pid
    with dbm.transaction(db):
        for data in _records():
            records.store(db, pid, data, "upload")
    med = records.assemble(db, pid)["medications"][0]["key"]
    with dbm.transaction(db):
        medications.set_change(db, pid, {"id": run.uid, "username": WHO}, med, None, hidden=True)
        family.set_hidden(db, pid, {"id": run.uid, "username": WHO}, "made:father", True)
