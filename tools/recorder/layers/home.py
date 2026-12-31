"""What says there is something to see: the profile's part of Household (household.part, running low, whether the app
opens there), what is waiting for the owner (look.records_part), What's new for the owner and the editors, what each
import brought and the import history; nothing where the profile has no import and no records."""
import datetime

NAME = "home"


def record(run):
    from server import clock, history, household, look, main, med_reminders, records, settings, whats_new
    db, pid, uid = run.db, run.pid, run.uid
    imports = [r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? ORDER BY id", (pid,))]
    if not (imports or records.served(db, pid)):
        return None

    class Today(datetime.date):   # look.py asks the machine's day, which the recorder's clock doesn't hold
        @classmethod
        def today(cls):
            return datetime.date.fromtimestamp(clock.time())
    day = settings.local_now(db, uid).date()
    zone = med_reminders._zone(settings.effective(db, None, uid)["dates.timeZone"][0])
    profiles = main._profiles_for(db, uid)
    out = {"day": day.isoformat(),
           "household": [household.part(db, p, day, zone) for p in profiles],
           "running_low": household.running_low(db, pid, day),
           "opens_first": household.opens_first(db, uid, profiles)}
    real, look.date = look.date, Today
    try:
        out["look"] = look.records_part(db, pid, uid)
    finally:
        look.date = real
    news = []
    for who, role in db.execute("SELECT user_id, role FROM memberships WHERE profile_id=? AND role IN ('owner', 'editor') "
                                "ORDER BY role != 'owner', user_id", (pid,)).fetchall():
        theirs = settings.local_now(db, who).date()
        news.append({"role": role, "news": whats_new.news(db, who, pid, theirs),
                     "count": whats_new.count(db, who, pid, theirs)})
    out["news"] = news
    out["imports"] = [{"import": i, "brought": whats_new.of_import(db, uid, pid, i, day)} for i in imports]
    out["history"] = history.entries(db, pid)
    return out
