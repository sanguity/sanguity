"""Where cycle tracking is on, or records it brought are still here after it was turned off: the exports with its box
ticked (the other layers leave it unticked), and the visit
summary without its section (the summary layer asks for it)."""
import os, sys

import canon

NAME = "cycle"


def record(run):
    from server import cycle_tracking, export, fhir_export, main, settings, summary   # noqa: F401
    db, pid, uid = run.db, run.pid, run.uid
    brought = cycle_tracking.imported_dir(pid)
    if not (cycle_tracking.is_on(db, pid) or os.path.isdir(brought) and os.listdir(brought)):
        return None
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    username = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()["username"]
    now = settings.local_now(db, uid)
    # POST /api/profiles/{pid}/summary/preview (routes_summary), the cycle box unticked
    sections = [x["id"] for x in summary.options(db, pid, uid)["sections"] if x["id"] != "cycle"][::-1]
    built = summary.build(db, pid, uid, name, {"sections": sections})
    # GET /api/profiles/{pid}/export?cycle=1, then &format=fhir (main.profile_export)
    p = export.plan(db, pid, cycle=True, activity=True, reader=uid)
    theirs = sys.modules["recorder_layers_export"].THEIRS
    everything = canon.zipped(b"".join(export.stream(p, username, now, uid=uid)),
                              as_given=lambda entry: entry.startswith(theirs))
    p = fhir_export.plan(db, pid, fhir_export.parts_of(""), cycle=True)
    zone = settings.effective(db, None, uid)["dates.timeZone"][0] or None
    bundle = canon.zipped(b"".join(fhir_export.stream(p, username, now, zone)),
                          as_given=lambda entry: entry.startswith("documents/"))
    bundle["entries"], documents = sys.modules["recorder_layers_fhir"].by_mention(bundle["entries"])
    return {"summary": built, "export": everything, "documents": documents, "fhir": bundle}
