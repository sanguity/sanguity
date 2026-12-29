"""The visit summary with every section the page offers this person ticked: what the page offers, what it previews, and
the PDF, as routes_summary.py makes them."""
import canon

NAME = "summary"


def record(run):
    from server import cycle_tracking, main, summary   # noqa: F401  (main: every section a feature adds is registered)
    db, pid, uid = run.db, run.pid, run.uid
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    offered = summary.options(db, pid, uid)
    if not cycle_tracking.is_on(db, pid):   # as the route does: cycle records are offered only while tracking is on
        offered["sections"] = [x for x in offered["sections"] if x["id"] != "cycle"]
    # asked for in reverse: the server prints them in its own order, which one that keeps the asked order would not
    built = summary.build(db, pid, uid, name, {"sections": [x["id"] for x in offered["sections"]][::-1]})
    pdf, fit = summary.render(built)
    return {"options": offered, "summary": built, "fit": fit,
            "filename": summary.filename(built["profile"], built["prepared"]), "pdf": canon.pdf(pdf)}
