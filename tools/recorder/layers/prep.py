"""Visit prep as the profile's owner and as an editor see it (routes_prep, the visit summary): the prep, what may be
pulled into it, the visits offered for each appointment and what the summary prints; nothing where there are neither
records nor a prep. Each person's day is their own."""
import json

NAME = "prep"


def _person(db, pid, uid, role):
    from server import records, settings, visitprep
    today = settings.local_now(db, uid).date()
    body = records.served(db, pid)
    view = visitprep.view(db, pid, uid, role, today)
    ids = [None, *(p["id"] for p in view["preps"])]
    idents = [None, *(p["appt"]["ident"] for p in view["preps"])]
    data = json.loads(body) if body else {}
    idents += [i for i in (visitprep.ident(u) for u in data.get("upcoming") or []) if i not in idents]
    return {"role": role, "today": today.isoformat(), "view": view,
            "candidates": {("general" if n is None else f"prep {n}"): visitprep.candidates(db, pid, uid, n, today)
                           for n in ids},
            "offers": {f"prep {n}": visitprep.offers(db, pid, n, today, uid) for n in ids[1:]},
            "print": [{"appointment": i, "rows": visitprep.print_rows(db, pid, uid, i, today)} for i in idents]}


def record(run):
    from server import records
    db, pid, uid = run.db, run.pid, run.uid
    kept = db.execute("SELECT 1 FROM visit_preps WHERE profile_id=? UNION SELECT 1 FROM visit_prep_items "
                      "WHERE profile_id=?", (pid, pid)).fetchone()
    if not (kept or records.served(db, pid)):
        return None
    editor = db.execute("SELECT user_id FROM memberships WHERE profile_id=? AND role='editor' ORDER BY user_id",
                        (pid,)).fetchone()
    people = [(uid, "owner")] + ([(editor[0], "editor")] if editor else [])
    return {"people": [_person(db, pid, who, role) for who, role in people]}
