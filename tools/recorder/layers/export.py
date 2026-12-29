"""Export everything, as the profile's owner downloads it: the activity log in it, cycle records not ticked."""
import canon

NAME = "export"

THEIRS = ("documents/", "uploads/", "journal/photos/", "insurance/")   # files the user gave (README.md, Zips)


def record(run):
    from server import export, settings
    db, pid, uid = run.db, run.pid, run.uid
    p = export.plan(db, pid, activity=True, reader=uid)
    now = settings.local_now(db, uid)
    username = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()["username"]
    data = b"".join(export.stream(p, username, now, uid=uid))
    return {"filename": export.filename(p["name"], now),
            "zip": canon.zipped(data, as_given=lambda name: name.startswith(THEIRS))}


def sections(value):
    """A large one by entry, and data.json by each of its keys."""
    entries = value["zip"]["entries"]
    out = {"filename": value["filename"], "entries": [[name, *rest] for name, _, *rest in entries]}
    for name, content, *_ in entries:
        parts = {name: content}
        if name == "data.json":
            parts = {f"{name}:{key}": part for key, part in canon.loads(content)}
        for key, part in parts.items():
            while key in out:   # a name used twice
                key += "#"
            out[key] = part
    return out
