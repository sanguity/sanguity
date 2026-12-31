"""made/child and made/child-boy: a child born early, a girl and a boy, with weights (a receiver's watch file) on the
day of birth, 365, 730 and 731 days after it and at 20 years, a height typed into About this person for each, a clinic's
weight in the records, workouts with heart rate and CGM days, and a CGM range of their own; the boy with a measured
maximum heart rate too.

made/child-young: a child of six on the case's day, with weights and heights at the far ends of the growth charts."""
import datetime, json, os, types

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
WHO = "recorder"   # the account's name, as record.py makes it
REQUEST = types.SimpleNamespace(client=types.SimpleNamespace(host="192.0.2.7"))
BORN = datetime.date(2006, 3, 1)
DUE = BORN + datetime.timedelta(days=70)
# (day after birth, kg, cm): birth, the due date, a year, the last day of the WHO's charts and the next, the day before
# 20 years and 20 years
MEASURED = ((0, 2.1, 43), (70, 3.4, 50), (365, 8.9, 72), (730, 11.6, 85), (731, 11.7, 85.5),
            ((datetime.date(2026, 2, 28) - BORN).days, 63.0, 168), ((datetime.date(2026, 3, 1) - BORN).days, 63.0, 168))


YOUNG = datetime.date(2020, 3, 1)
# far above and below the WHO's and the CDC's charts, in weight, height and BMI
ENDS = ((365, 20.0, 75), (500, 5.0, 78), (1461, 35.0, 120), (1826, 10.0, 121))


def cases(fixtures):
    return [Case("made/child", "UTC", AT, _load("female", 0, BORN, DUE, MEASURED, (365 * 8, 365 * 19))),
            Case("made/child-boy", "UTC", AT, _load("male", 201, BORN, DUE, MEASURED, (365 * 8, 365 * 19))),
            Case("made/child-young", "UTC", AT, _load("female", 0, YOUNG, None, ENDS, (365 * 4, 365 * 5)))]


def _day(born, n):
    return (born + datetime.timedelta(days=n)).isoformat()


def _watch(db, pid, born, measured, ran):
    """The watch summary as a receiver writes it."""
    from server import crypto
    cgm = [[f"2026-11-{d:02d}", [60 + d] + [(d + n) % 4 for n in range(150)]] for d in range(1, 8)]
    workouts = [{"key": f"made:run-{n}", "type": "Running", "start": f"{_day(born, day)}T09:00:00+00:00",
                 "end": f"{_day(born, day)}T09:30:00+00:00", "min": 30,
                 "hr": {"avg": 140, "max": 190, "hist": [[90, 300], [120, 600], [150, 600], [185, 300]]}}
                for n, day in enumerate(ran)]
    summary = {"updated": "2026-11-15T00:00:00+00:00", "tz": "UTC", "last_payload": None,
               "metrics": [{"key": "weight", "name": "Weight", "unit": "kg", "group": "Body",
                            "pts": [[_day(born, n), kg] for n, kg, _ in measured]},
                           {"key": "glucose_dist", "name": "CGM readings by whole mg/dL", "unit": "readings",
                            "group": "Glucose", "pts": cgm}],
               "exercise": workouts}
    path = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, json.dumps(summary).encode())


def _load(sex, max_hr, born, due, measured, ran):
    def load(run):
        from server import db as dbm, main, records, routes_person, settings, targets, watch_keys   # noqa: F401
        db, pid, uid = run.db, run.pid, run.uid
        owner = {"id": uid, "username": WHO}
        with dbm.transaction(db):
            watch_keys.rotate(db, pid, uid)
            records.store(db, pid, {"events": [{"id": 1, "k": "visit", "t": f"{_day(born, 549)}T09:00:00",
                                                "title": "Made-up well-child visit", "key": "child:1"}],
                                    "details": {}, "labs": [], "costs": [],
                                    "clinicWeights": [[_day(born, 549), 20.5, "Made Clinic"]]}, "upload")
        _watch(db, pid, born, measured, ran)
        with dbm.transaction(db):
            routes_person.apply(db, owner, pid, lambda have: {
                "birthDate": born.isoformat(), **({"dueDate": due.isoformat()} if due else {}), "sex": sex,
                "heights": [{"date": _day(born, n), "cm": cm} for n, _, cm in measured]}, REQUEST)
            settings.put(db, "person.targets", targets.check({"cgm": {"low": 70, "high": 160}}), pid=pid, by=uid)
            if max_hr:
                settings.put(db, "person.maxHr", max_hr, pid=pid, by=uid)
    return load
