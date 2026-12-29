"""A lab day's PDF (POST /api/profiles/{pid}/summary/lab-day, routes_summary) of the day with the most results, the
latest of such days: as it opens; with three of the day's labs and two others charted over 6 months; and with all the day's labs charted over
everything. Nothing where no day has results."""
import collections

import canon

NAME = "labday"


def record(run):
    from server import labday, records, summary
    db, pid, uid = run.db, run.pid, run.uid
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    data, tz = records.assemble(db, pid) or {}, summary.time_zone(db, uid)
    days = collections.Counter(summary.local_day(p[0], tz) for s in data.get("labs") or [] for p in s.get("pts") or [] if p)
    del days[None]
    for day in sorted(days, key=lambda d: (days[d], d), reverse=True):
        try:
            first = labday.build(db, pid, uid, name, {"day": day})
        except labday.LabDayError:   # nothing of that day is on a lab day (hidden by hand)
            continue
        break
    else:
        return None
    here = list(dict.fromkeys(r["name"] for r in first["results"]))
    others = [x["name"] for x in summary.options(db, pid, uid)["labs"] if x["name"] not in here]
    out = []
    for asked in ({"day": day}, {"day": day, "charts": here[:3], "more": others[:2], "span": "6m"},
                  {"day": day, "charts": here, "span": "all"}):
        built = labday.build(db, pid, uid, name, asked)
        out.append({"asked": asked, "built": built, "unprintable": labday.unprintable(built),
                    "filename": labday.filename(name, day), "pdf": canon.pdf(labday.render(built))})
    return {"days": out}
