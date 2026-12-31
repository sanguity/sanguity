"""The lab series ready to draw (series.ready) as each owner and editor of the profile sees them, in their own units,
time zone and names; nothing where no one has a series."""
NAME = "charts"


def _plain(v):
    """A named tuple as an object of its fields, any other tuple as a list."""
    if hasattr(v, "_asdict"):
        return {k: _plain(x) for k, x in v._asdict().items()}
    return [_plain(x) for x in v] if isinstance(v, (list, tuple)) else v


def record(run):
    from server import series, settings, summary
    db, pid = run.db, run.pid
    out = []
    for who, role in db.execute("SELECT user_id, role FROM memberships WHERE profile_id=? AND role IN ('owner', 'editor') "
                                "ORDER BY role != 'owner', user_id", (pid,)).fetchall():
        today, tz = settings.local_now(db, who).date(), summary.time_zone(db, who)
        out.append({"role": role, "zone": str(tz) if tz else None,   # (None: the server's own)
                    "units": settings.merged(db, pid, who).get("units"),
                    "series": _plain(series.ready(db, pid, today, who))})
    return out if any(p["series"] for p in out) else None


def sections(value):
    """A large one by each person's series, so that a difference is named."""
    return {f"{n} {s['name']} {s['unit']} {m}": s for n, p in enumerate(value) for m, s in enumerate(p["series"])}
