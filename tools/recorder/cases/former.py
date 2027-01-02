"""made/former: a lab day whose date was corrected by a member who set their time zone only afterwards and was then
removed. The correction keeps no time zone of its own, so the one the member has set says which day a result with a UTC
offset moves to."""
import datetime

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()


def cases(fixtures):
    return [Case("made/former", "UTC", AT, _load)]


def _load(run):
    from server import accounts, db as dbm, edits, records, settings
    db, pid = run.db, run.pid
    helper = accounts.create(db, "helper", password="quiet meadow copper finch")[0]
    data = {"events": [{"id": 1, "k": "lab", "t": "2026-10-01T09:00:00", "title": "Made-up lab day", "key": "made:day"}],
            "details": {}, "costs": [],
            "labs": [{"name": "Glucose", "unit": "mg/dL", "panel": "Made panel", "key": "made:glucose",
                      "pts": [["2026-10-01T23:30:00+00:00", 90, 70, 99, "", "", ""]]}]}
    with dbm.transaction(db):
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (helper, pid))
        records.store(db, pid, data, "upload")
    day = next(e["id"] for e in records.assemble(db, pid, raw=True)["events"] if e.get("key") == "made:day")
    with dbm.transaction(db):
        edits.add(db, pid, helper, "date", day, t="2026-10-05")
        settings.put(db, "dates.timeZone", "Pacific/Auckland", uid=helper, by=helper)
    with dbm.transaction(db):   # as the app's Sharing removes someone
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (helper, pid))
        accounts.end_lost_access(db)
