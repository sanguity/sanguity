"""Every document downloaded together (GET /api/profiles/{pid}/doc-zip, routes_doccat.doc_zip), in the order the
records list them, and three asked for in another order; nothing where there is none."""
import canon

NAME = "download"


def record(run):
    from server import records
    db, pid = run.db, run.pid
    listed = (records.document_list(db, pid) or (None, {}))[1]
    if not listed:
        return None
    every = list(listed)
    picked = list(dict.fromkeys((every[-1], every[0], every[len(every) // 2])))   # out of the list's own order
    return {**_downloaded(run, every), "asked": {"documents": picked, **_downloaded(run, picked)}}


def _downloaded(run, asked):
    """The reply to ?docs=asked, by the route's own function: the reply it makes is taken as it is handed to
    StreamingResponse, and its note in the activity log that each document was opened (_opened) isn't written."""
    from server import doccat, routes_doccat
    replied = []
    kept = routes_doccat.StreamingResponse, routes_doccat._opened
    routes_doccat.StreamingResponse = lambda body, media_type, headers: replied.append((body, headers))
    routes_doccat._opened = lambda *args: None
    try:
        user = run.db.execute("SELECT id, username FROM users WHERE id=?", (run.uid,)).fetchone()
        routes_doccat.doc_zip(run.pid, None, ",".join(asked[:doccat.ZIP_MOST]), dict(user), run.db)
    finally:
        routes_doccat.StreamingResponse, routes_doccat._opened = kept
    (body, headers), = replied
    return {"disposition": headers["Content-Disposition"],
            "zip": canon.zipped(b"".join(body), as_given=lambda name: True)}
