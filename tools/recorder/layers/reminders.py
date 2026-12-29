"""Medicine reminders and supply, over the 18 days up to the case's instant:

listing    the schedule lines (med_reminders.listing)
moments    each dose time of a line that reminds (notify._dose_times), with its offset on its line's clock: what was
           due, as the lines stand now, whether or not it would be sent
open       those of them still to say (notify._open_doses): not of a medicine gone or stopped, not logged already
sent       the rows the sender made (notify_sent) as the case's history was replayed, a dose's with "still": whether it
           would be sent if tried now (notify._still_due)
scheduled  what Today lists each day (med_log.scheduled), and counts (med_log.schedule_counts): for each medicine with
           a line, null for one that's gone
supply     each current medicine's count (supply.estimate), and remind_due those to be said today
feed       the person's calendar feed (calendar.build), minimal and full, with its address

Making the feed writes."""
import os
from datetime import datetime, timedelta

NAME = "reminders"
WRITES = True
DAYS = 18   # from before London's clocks went back to the made-up case's instant
SITE = "http://sanguity.example"   # made up: where the app is opened, for the feed's links


def record(run):
    from server import clock, med_log, med_reminders, medications, notify, settings, supply, watch_store
    db, pid = run.db, run.pid
    lines = med_reminders.listing(db, pid)

    def said(due):
        out = []
        for r, day, hm, at in due:
            zone = notify._zone(db, r, pid)
            local = datetime.fromtimestamp(at, zone) if zone is not None else datetime.fromtimestamp(at).astimezone()
            out.append({"line": r["id"], "day": day.isoformat(), "time": hm, "at": at, "local": local.isoformat()})
        return out

    now, moments, still = clock.time(), [], []
    # a day at a time: _dose_times looks at the day of `until` and the day before it, no further
    for i in range(DAYS):
        since = now - (DAYS - i) * 86400
        due = notify._dose_times(db, pid, since, since + 86399)   # (both ends are in: a second short)
        moments += said(due)
        still += said(notify._open_doses(db, pid, due))
    sent = [dict(row) for row in db.execute("SELECT * FROM notify_sent ORDER BY id")]
    for row in sent:
        if row["kind"] == "doses":
            row["still"] = notify._still_due(db, row)

    meds, scheduled, counts = med_reminders.current(db, pid), {}, {}
    days = [clock.today() - timedelta(days=n) for n in range(DAYS, -1, -1)]
    doses, of = med_log.listing(db, pid), med_log.phone_med(meds.values())
    watch = watch_store.load(db, pid)
    phone = med_log.phone_doses(watch, med_reminders._zone((watch or {}).get("tz")))
    wall = settings.local_now(db, run.uid)
    for key in dict.fromkeys(r["med"] for r in lines):
        m = meds.get(key)
        if m is None:
            scheduled[key] = counts[key] = None
            continue
        its = [r for r in lines if r["med"] == key]
        stops = (m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by"))
        scheduled[key] = {d.isoformat(): med_log.scheduled(its, d, *stops) for d in days}
        logged = [d for d in doses if d["med"] == key] \
            + [{**d, "phone": True} for d in phone if of(d["name"], d["t"][:10]) == key]
        counts[key] = med_log.schedule_counts([r for r in its if not r["paused"]], logged, days, wall, *stops)
    estimate = supply.estimate(db, pid, clock.today())
    return {"listing": lines, "moments": moments, "open": still, "sent": sent, "scheduled": scheduled, "counts": counts,
            "supply": list(estimate.values()), "remind_due": supply.remind_due(db, pid, clock.today()),
            "feed": _feed(run)}


def _feed(run):
    """The person's own feed, made if they have none: {address (None for one there already: only its token's hash is
    kept), minimal, full}."""
    from server import calendar
    db, pid, token = run.db, run.pid, None
    if calendar.mine(db, pid, run.uid) is None:
        token = calendar.create(db, pid, run.uid, tz=os.environ["TZ"])
        row = calendar.find(db, pid, token)   # as a fetch finds it
    else:
        row = db.execute("""SELECT f.*, p.name AS profile_name FROM calendar_feeds f
                            JOIN profiles p ON p.id = f.profile_id WHERE f.profile_id=? AND f.user_id=?""",
                         (pid, run.uid)).fetchone()
    # as routes_calendar._url (it can't be imported alone)
    address = token and f"api/profiles/{pid}/calendar.ics?token={token}"
    return {"address": address, **{details: calendar.build(db, {**dict(row), "details": details}, SITE)
                                   for details in calendar.DETAILS}}
