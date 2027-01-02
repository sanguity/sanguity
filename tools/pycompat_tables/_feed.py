"""What the tables records_calendar and records_due share: made-up profiles as rows (the shape of the recorder's rows
layer), and 0.4.2's server reading them from a database in memory."""
import base64, contextlib, hashlib, json, random, sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pycompat_tables import _meds, _schedules
from pycompat_tables.records_entries import entries, opened
from pycompat_tables.records_spans import records

# the recorder's pepper: bytes 32 to 63
PEPPER = bytes(range(32, 64))
UTC = timezone.utc
NY = "America/New_York"

PROFILE = ["id", "name", "created", "linked_build", "build_mtime", "watch_file", "records_rev", "settings_seeded", "uid"]
STAMPED = ["created_by", "created_name", "created", "changed_by", "changed_name", "changed"]
COLUMNS = {
    "profiles": PROFILE,
    "users": ["id", "username", "is_admin", "disabled", "created"],
    "memberships": ["user_id", "profile_id", "role"],
    "settings": ["id", "key", "profile_id", "user_id", "value", "sealed", "changed", "changed_by"],
    "imports": ["id", "profile_id", "at", "origin", "format", "meta", "synced", "connection_id", "note", "name",
                "created_by"],
    "events": ["id", "profile_id", "import_id", "cost_seq", "key_hash", "body", "detail", "cost"],
    "series": ["id", "profile_id", "import_id", "key_hash", "body"],
    "results": ["id", "profile_id", "import_id", "series_id", "body"],
    "labmaps": ["id", "lookup", "importer", "source", "target", *STAMPED, "import_id", "used", "checked", "profile_id"],
    "labmap_changes": ["id", "profile_id", "series", "value", "created_by", "at"],
    "med_entries": ["id", "profile_id", "body", *STAMPED],
    "med_doses": ["id", "profile_id", "body", *STAMPED],
    "med_reminders": ["id", "profile_id", "body", "remind", *STAMPED, "paused"],
    "med_supply": ["id", "profile_id", "body", *STAMPED],
    "followups": ["id", "profile_id", "body", *STAMPED],
    "records_requests": ["id", "profile_id", "body", "import_id", *STAMPED],
    "claim_appeals": ["id", "profile_id", "body", *STAMPED],
    "cost_bills": ["id", "profile_id", "body", *STAMPED],
    "notify_optins": ["user_id", "profile_id", "kind", "created"],
    "notify_sent": ["id", "key", "user_id", "profile_id", "kind", "state", "tries", "next_at", "created", "sent"],
}
# columns that hold JSON, sealed or not, in the server's database
SEALED = {"meta", "body", "detail", "cost", "value", "sealed", "source"}


def server():
    _meds.server()
    from server import (appeals, calendar, clock, config, db, followups, labmap, med_log, med_reminders, med_supply,
                        medications, notify, records as served, rec_requests, security, settings, supply, watch_store)
    return locals()


def database(tables):
    """The tables in a database in memory, JSON written as text (nothing is sealed here)"""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    for table, columns in COLUMNS.items():
        unique = ", UNIQUE(key)" if table == "notify_sent" else ""
        named = ", ".join(f"{c} INTEGER PRIMARY KEY" if c == "id" else f'"{c}"' for c in columns)
        db.execute(f"CREATE TABLE {table}({named}{unique})")
        for row in tables.get(table, []):
            values = [json.dumps(row[c]) if c in SEALED and row[c] is not None else row[c] for c in columns]
            db.execute(f"INSERT INTO {table} VALUES({', '.join('?' * len(columns))})", values)
    # the server's own index, which settles who of two that asked in one second is the first
    db.execute("CREATE INDEX notify_optins_profile ON notify_optins(profile_id, kind)")
    return db


def assembled(db, s, pid):
    """What the records put together hold of the medicines, as records.served answers it"""
    events, details = [], {}
    for r in db.execute("SELECT id, import_id, body, detail FROM events ORDER BY id"):
        events.append({**json.loads(r["body"]), "id": r["id"], "imp": r["import_id"]})
        if r["detail"] is not None:
            details[str(r["id"])] = json.loads(r["detail"])
    if len([1 for _ in db.execute("SELECT id FROM imports")]) > 1:
        events.sort(key=lambda e: e.get("t") or "")
    medications = s["medications"]
    meds = medications.history({"events": events, "details": details})
    meds, hidden = medications.with_entries(meds, medications.listing(db, pid))
    return {"medications": meds, "hiddenMeds": hidden, "reminders": s["med_reminders"].listing(db, pid),
            "doses": s["med_log"].listing(db, pid), "supply": s["med_supply"].listing(db, pid)}


@contextlib.contextmanager
def reading(tables, now, today, server_zone, watch):
    """The server reading these tables at the instant `now`, its own day `today` and zone given: (db, its modules)"""
    s = server()
    db = database(tables)
    stamp = int(now.timestamp())

    def effective(_db, pid, uid):
        out = {"dates.timeZone": ["", None], "meds.refillLead": [7, None]}
        for row in tables.get("settings", []):
            if (row["profile_id"], row["user_id"]) in ((None, None), (pid, None), (None, uid)):
                out[row["key"]] = [row["value"], None]
        return out

    def providers(_db, pid):
        bills = [{"id": r["id"], **r["body"]} for r in tables.get("cost_bills", [])]
        appeals = [{"id": r["id"], **r["body"]} for r in tables.get("claim_appeals", [])]
        return s["appeals"].claim_providers({"appeals": appeals, "oop": {"bills": bills}})

    patched = [
        (s["security"], "_pepper", PEPPER),
        (s["settings"], "effective", effective),
        (s["served"], "served", lambda _db, pid: json.dumps(assembled(db, s, pid))),
        (s["served"], "appeal_providers", providers),
        (s["watch_store"], "load", lambda _db, pid, left=None: watch),
        (s["db"], "now", lambda: stamp),
        (s["notify"], "configured", lambda: True),
        (s["clock"], "now", lambda tz=None: now.astimezone(tz) if tz else now.astimezone().replace(tzinfo=None)),
    ]
    was = [(o, n, getattr(o, n)) for o, n, _ in patched]
    try:
        with _meds.told(today, False), opened(), _schedules.clock_in(server_zone):
            for o, n, v in patched:
                setattr(o, n, v)
            yield db, s
    finally:
        for o, n, v in was:
            setattr(o, n, v)
        db.close()


# ---------------------------------------------------------------- made-up profiles

def stamped(rid, body, by=1, changed_by=None, at=1767225600, **more):
    return {"id": rid, "profile_id": 1, "body": body, "created_by": by, "created_name": "sample", "created": at,
            "changed_by": changed_by, "changed_name": "other" if changed_by else None,
            "changed": at + 5 if changed_by else None, **more}


def profile(zones):
    return {"profiles": [{"id": 1, "name": zones, "created": 1, "linked_build": 0, "build_mtime": None,
                          "watch_file": None, "records_rev": 1, "settings_seeded": 0, "uid": "ab" * 16}],
            "users": [{"id": i, "username": f"user{i}", "is_admin": 0, "disabled": 0, "created": 1} for i in (1, 2, 3)],
            "memberships": [{"user_id": i, "profile_id": 1, "role": "owner" if i == 1 else "viewer"} for i in (1, 2, 3)],
            "imports": [an_import(1)], **{t: [] for t in COLUMNS if t not in ("profiles", "users", "memberships",
                                                                             "imports")}}


def an_import(iid, meta=None, origin="upload", fmt="fhir"):
    return {"id": iid, "profile_id": 1, "at": 1767225600 + iid, "origin": origin, "format": fmt, "meta": meta or {},
            "synced": None, "connection_id": None, "note": None, "name": None, "created_by": 1}


def zone_setting(rid, uid, zone):
    return {"id": rid, "key": "dates.timeZone", "profile_id": None, "user_id": uid, "value": zone, "sealed": None,
            "changed": 1, "changed_by": None}


def medicines(r, tables, today):
    """Records' medicines, the person's own entries and changes: the medications they make"""
    s = server()
    events, details = records(r, r.choice([1, 2, 3, 4, 6]))
    imports = sorted({e.get("imp", 1) for e in events})
    tables["imports"] = [an_import(i) for i in range(1, max(imports) + 1)]
    for e in events:
        tables["events"].append({"id": e["id"], "profile_id": 1, "import_id": e.get("imp", 1), "cost_seq": None,
                                 "key_hash": None, "body": {k: v for k, v in e.items() if k not in ("id", "imp")},
                                 "detail": details[str(e["id"])], "cost": None})
    tables["events"].sort(key=lambda e: e["id"])
    with _meds.told(today, False):
        meds = s["medications"].history({"events": events, "details": details})
        for row in entries(r, meds):
            tables["med_entries"].append(stamped(row["id"], row["body"], at=row["created"]))
        with opened():
            db = database(tables)
            meds = assembled(db, s, 1)["medications"]
            db.close()
    return meds


def clocked(local, minutes):
    return (local - timedelta(minutes=minutes)).strftime("%H:%M")


def reminder(r, rid, m, near=None):
    """A schedule line of medicine m; near: a wall time some of its times come shortly before"""
    line = _schedules.line(r, rid, m, r.choice(["tablet", "ml"]))
    if near is not None and line["times"] and r.random() < .85:
        line["times"] = sorted(clocked(near, r.choice([0, 1, 5, 14, 15, 16, 60, -1])) for _ in line["times"])
        line["on"], line["paused"] = r.random() < .95, r.random() < .05
        line["from"], line["until"] = r.choice(["2026-01-10", "2026-01-10", line["from"]]), r.choice([None, None, line["until"]])
        line["days"] = list(_schedules.WEEK) if r.random() < .8 else line["days"]
        line.pop("resumed", None)
    if line["from"] in ("2026-02-30", "0001-01-01") and r.random() < .5:
        line["from"] = "2026-03-01"
    for k in ("id", "on", "paused", "changed"):
        line.pop(k, None) if k == "id" else None
    on, paused, changed = line.pop("on"), line.pop("paused"), line.pop("changed")
    if line["tz"] and r.random() < .15:
        line["tz"] = r.choice(["Europe/London", "Asia/Kolkata", "Australia/Lord_Howe", "Europe/Dublin", "Etc/GMT+12",
                               "Not/AZone"])
    return stamped(rid, line, at=changed or 1767225600, remind=int(on), paused=int(paused))


def supply_row(r, rid, m):
    counts = [{"day": r.choice(["2026-10-01", "2026-11-01", "2026-11-14", "2026-03-01"]),
               "amount": r.choice([0, 30, 100, 200, 400]), "unit": r.choice(["tablet", "tablet", "tablet", "ml"])}]
    body = {"med": m["key"], "name": r.choice([m["name"], "Exam\u202eplol \x01\t 5", ""]), "remind": r.random() < .85,
            "off": r.random() < .05, "lead": r.choice([None, 1, 7, 60]), "counts": counts,
            "usual_days": r.choice([None, 30]), "usual_qty": r.choice([None, {"amount": 60, "unit": "tablet"}])}
    return stamped(rid, body)


def steady_line(r, rid, m, unit="tablet"):
    """A daily line of medicine m, Remind me on, at one time with one or two amounts: what a count of units runs by"""
    amounts = [{"amount": r.choice([1, 2, 0.5]), "unit": unit}]
    times = [r.choice(["08:00", "20:00"])]
    if r.random() < .35:
        times.append(times[0])
        amounts.append(r.choice([dict(amounts[0]), {"amount": 5, "unit": "ml"}, {"amount": None, "unit": ""}]))
    body = {"med": m["key"], "name": m["name"], "times": times, "amounts": amounts, "days": list(_schedules.WEEK),
            "from": "2026-01-10", "until": None, "tz": r.choice(["", NY]), "asneeded": False, "dose": None}
    return stamped(rid, body, remind=1, paused=0)


def watch_of(r, meds, near):
    """A watch summary's doses of these medicines, about the wall times given"""
    if not meds or r.random() < .4:
        return None
    rows = []
    for _ in range(r.choice([1, 3, 8])):
        at = near - timedelta(minutes=r.choice([0, 5, 16, 20, 60, 180, 1440]))
        rows.append([at.strftime("%Y-%m-%dT%H:%M:00") + r.choice(["", "-05:00", "+00:00", "Z"]),
                     r.choice(meds)["name"], r.choice(["taken", "skipped", "taken", "other"]), r.choice([1, 2.5, None]),
                     r.choice(["tablet", ""]), r.choice(["app", ""])])
    return {"tz": r.choice([NY, "UTC", "Asia/Kolkata", None, "Not/AZone"]), "med_doses": rows}
