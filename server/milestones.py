"""Milestones in the app (#39): moving the old ones into the "milestones" setting (server/settings.py).

Before #39 a profile's milestones were part of its records: corrections.json's "milestones" (or its older single
"diagnosis_date") went into the setup build's data.json, and every data.json import (an export, the demo) kept its
own in the import's meta. The page read them from there. Now they are a profile setting, changed on the Settings
page, and the page reads them from the settings it loads.

  migrate()   once, at start-up: each profile without milestones set gets those of its imports' meta, and a
              profile linked to the setup build (else the first profile) also corrections.json's. After that
              corrections.json is not needed (build.py no longer reads it).

Later imports leave the setting alone (so undoing one restores exactly what was there), with one exception: an
export from before #39 loaded back in whole (profiles.import_dataset, which replaces the profile's settings with
the export's settings.json) brings the milestones its data.json holds when its settings.json has none.

A milestone the setting refuses (no date, a name too long) is left out, with a line in the log; when more than one
is marked primary, the earliest stays primary.
"""
import json

from . import crypto, db as dbm, settings

KEY = "milestones"
MIGRATED = "milestones_migrated"   # meta: when the milestones of imports and corrections.json were moved in


def old(obj):
    """The milestones in a data.json's meta or corrections.json (the older single date as one "Diagnosis")."""
    if not isinstance(obj, dict):
        return []
    ms = [m for m in obj.get("milestones") or [] if isinstance(m, dict) and m.get("date")] \
        if isinstance(obj.get("milestones"), list) else []
    if not ms:
        d = obj.get("diagnosis_date") or obj.get("dxDate")
        if isinstance(d, str) and d:
            ms = [{"date": d, "label": "Diagnosis"}]
    return ms


def clean(items, where):
    """items, each checked on its own (a bad one left out, said in the log), with at most one primary."""
    check = settings.SETTINGS[KEY].clean
    out = []
    for m in items:
        try:
            out += check([{k: m.get(k) for k in ("date", "label", "primary") if m.get(k) is not None}])
        except settings.SettingError as e:
            print(f"{where}: a milestone was left out: Settings doesn't take its date or label", flush=True)   # (#1065: not
            # the refusal's words, which can quote the label)
    out.sort(key=lambda m: (m["date"], m["label"]))
    seen = False
    for m in out:
        if m.get("primary"):
            if seen:
                del m["primary"]
            seen = True
    return check(out)


def _row(db, pid):
    return db.execute("SELECT value, sealed FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid)).fetchone()


def _has(db, pid):
    """Whether the profile has milestones set, one's that can't be read too: they're never written over."""
    return _row(db, pid) is not None


def _set(db, pid):
    """The profile's milestones as they're set now, or None; raises (UNREAD) where they can't be read."""
    r = _row(db, pid)
    return settings._load(r) if r else None


# meta: still waiting on what couldn't be read, {"meta": [profile ids], "corr": {profile id: a keyed hash of the
# milestones it was given without corrections.json's}}
WAITING = "milestones_waiting"
UNREAD = (OSError, ValueError, TypeError, KeyError, AttributeError, crypto.KeyError_)


def _from_file(path):
    """corrections.json's milestones (none without one), or None when it can't be read."""
    try:
        return old(json.loads(crypto.read_file(path).decode("utf-8"))) if path else []
    except UNREAD as e:
        print(f"corrections.json can't be read ({type(e).__name__}); its milestones weren't moved into the "
              "app. It's tried again at the next start, or add them on the profile's page, under Profile → Milestones.",
              flush=True)
        return None


def _from_records(db, pid):
    """The milestones the profile's records hold, or None when they can't be read."""
    from . import records
    try:
        return old(records.metas(db, pid))
    except UNREAD as e:
        print(f"Profile {pid}'s milestones can't be read from its records ({type(e).__name__}); tried again at the next "
              "start.", flush=True)
        return None


def _give(db, pid, ms):
    """Set the profile's milestones to what Settings takes of ms. -> how many profiles given some (0 or 1)"""
    ms = clean(ms, f"profile {pid}'s milestones") if ms else []
    if ms:
        settings.put(db, KEY, ms, "profile", pid)
    return 1 if ms else 0


def _waiting(db):
    try:
        got = json.loads(dbm.meta_get(db, WAITING) or "{}")
        return {"meta": [int(p) for p in got.get("meta") or []],
                "corr": {int(p): str(h) for p, h in (got.get("corr") or {}).items()}}
    except (ValueError, TypeError, AttributeError):
        return {"meta": [], "corr": {}}


def _as_given(db, pid):
    """A keyed hash of the profile's milestones as they're set now (records' key_hash secret: nothing plain says them)."""
    from . import records
    return records._hash(records._key_secret(db), json.dumps(_set(db, pid), sort_keys=True))


def migrate(db):
    """Once, at start-up (after the first profile exists). Returns the number of profiles given milestones, or None
    when it had already run or has to wait (corrections.json there, but no profile yet). A profile whose records or
    corrections.json can't be read is noted (WAITING) and tried again at every start; the others are done. One given its
    records' milestones without the file's has the file's added to them only if they're still as they were given:
    changed in the app since, they're the person's."""
    from . import edits, repairs
    done, was = dbm.meta_get(db, MIGRATED), _waiting(db)
    if done and not any(was.values()):
        repairs.tried(db, "milestones")
        return None
    pids = [r["id"] for r in db.execute("SELECT id FROM profiles ORDER BY id")]
    path = edits.corrections_file()
    if not done and path and not pids:
        repairs.tried(db, "milestones", owed=True)   # the file waits for a profile
        return None
    corr = _from_file(path)
    linked = [r["id"] for r in db.execute("SELECT id FROM profiles WHERE linked_build=1 ORDER BY id")] or pids[:1]
    n, still = 0, {"meta": [], "corr": {}}
    with dbm.transaction(db):
        for pid in pids if not done else [p for p in was["meta"] if p in pids]:
            if _has(db, pid):
                continue
            mine = _from_records(db, pid)
            if mine is None:
                still["meta"].append(pid)
                continue
            n += _give(db, pid, mine + ((corr or []) if pid in linked else []))
            if corr is None and pid in linked:
                still["corr"][pid] = _as_given(db, pid)
        for pid, given in ((p, h) for p, h in was["corr"].items() if p in pids):
            try:
                same = None if corr is None else _as_given(db, pid) == given
            except UNREAD:   # what they are now can't be told: the file's wait
                same = None
            if same is None:
                still["corr"][pid] = given
            elif same:
                n += _give(db, pid, (_set(db, pid) or []) + corr)
        if not done:
            dbm.meta_set(db, MIGRATED, str(dbm.now()))
        dbm.meta_set(db, WAITING, json.dumps(still) if any(still.values()) else None)
    repairs.tried(db, "milestones", [f"profile {p}" for p in still["meta"]] + (["corrections.json"] if still["corr"] else []))
    return n


def repair_state(db):
    """migrate's (repairs.py)."""
    from . import repairs
    return repairs.state(db, {"milestones": lambda: not dbm.meta_get(db, MIGRATED) or dbm.meta_get(db, WAITING)})
