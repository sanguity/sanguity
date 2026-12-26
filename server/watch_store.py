"""A profile's watch and scale summary: what the Health tab reads, from a phone receiver and from imports.

The summary is the shape watch/receiver.py writes as daily.json: {"metrics": [{key, name, unit, group,
pts: [[day, value]]}], "exercise": [{start, end, name, kind, minutes, key?}], ...}. A daily point is identified by
(metric key, day) and a workout by its `key` (when it has one) or else its start time, so a later import that
overlaps an earlier one replaces those days and workouts instead of adding to them. A value may be a list: a CGM
day's readings by whole mg/dL (glucose_dist, #234) and by hour of the day (glucose_hourly, #303, the page's 24-hour
profile) are its points like any other, a day's replaced whole.

Where it is kept, in the profile's own folder (so encryption at rest, deletion and backups cover it):
  <profile_dir>/watch/imports/<import id>.json   each Apple Health import's own summary, as it came in (issue #24),
                                                 so undoing that import removes exactly what it brought
  <profile_dir>/watch/imports/legacy.json        what was imported before imports were kept apart (moved there at
                                                 start-up by migrate), and anything saved without an import id
                                                 (server.manage import-apple-health); it can't be undone
  <profile_dir>/watch/daily.json         the imports merged, for a profile with no watch file of its own;
                                         profiles.watch_file is pointed at it (and back to none when nothing is left)
  <profile_dir>/watch/apple-health.json  the imports merged, for a profile that already reads another file (a
                                         receiver's), kept beside it and merged in when read, the receiver winning
                                         (but over a day typed in, #822)
  <profile_dir>/watch/ecg/<16 hex>.json.gz  an imported ECG recording's samples (#182, server/ecg.py), one file per
                                         recording by its key (so the same recording in two exports is one file),
                                         read only when its drawer opens; rebuild removes those no import lists any more
  <profile_dir>/watch/cycle/<import id>.json  an Apple Health import's cycle records (#223), only while tracking is
                                         on: never in a summary here (cycle_tracking.py has them)
The merged file is rebuilt (rebuild) from the imports' own files, legacy first and then by import id, a later import
winning per day and workout as it did when it came in; only files whose import still exists count. All are sealed
with the app's key (crypto.write_file). A daily measure's days typed in on Sources (weight or steps at home, an import
of origin "manual") are listed as its "typed" (#783): rebuild marks them, and a merge keeps the mark with the day's
value, so a weight typed in is never judged as a scale's (measures.scale_left_out) and is said as typed in. A day
typed in is the one shown, over the phone's (the receiver's file) or an export's of that day, whichever came first
(#822: it was saved and shown nowhere), until another typed in replaces it or its save is undone; the save says what
it replaces (manual_items.watch_replaces).
"""
import contextlib, json, os, re, secrets
from datetime import datetime, timezone

from . import config, crypto, db as dbm, ecg, kinds, profiles as prof

SIDE = "apple-health.json"
LEGACY = "legacy.json"   # imported before imports were kept apart, or with no import id: not undoable
UNDOING = ".undoing-"     # a summary set aside by an undo that has not committed yet (forget_import)
UNSAVED = UNDOING + "unsaved-"   # (phone mode) one of a save that failed (drop_unsaved)
UNSURE = UNDOING + "unsure-"     # (phone mode) one that may never have been saved, on a phone where nothing may be deleted: shown nowhere
STALE = ".stale-"         # a mark: the merged file may lack something, as an undo stopped or failed half-way. The next start merges again
SAVING = ".saving-"       # (phone mode) a mark: the import of this number is being saved; without that import, its summary never was
# lists of readings one by one, [time, value(s)..., source, app] (the phone's, watch/receiver.py #180 #184; typed in
# at home, app "Typed in", manual_items.py #224): list -> where its app is in a row
READINGS = {"bp_readings": 5, "temp_readings": 3, "glucose_readings": 3, "spo2_readings": 3}
# the daily summaries of readings, counted on their own (measure_counts): home blood pressure and body temperature
# (apple_health.VITALS_META, the receiver's too) and glucose, not days of activity data (#534, #556)
READ_DAILY = ("bp_", "body_temp", "glucose_")
TYPED_ORIGIN = "manual"   # imports.origin of records typed in on Sources (routes_manual.NAME)
TYPED_MARKED = "watch.typed"   # the meta key once every merged file marks the days typed in (#783; migrate)


def own_path(pid):
    return os.path.join(prof.profile_dir(pid), "watch", "daily.json")


def side_path(pid):
    return os.path.join(prof.profile_dir(pid), "watch", SIDE)


def imports_dir(pid):
    return os.path.join(prof.profile_dir(pid), "watch", "imports")


def layer_path(pid, import_id=None):
    """Where one import's own summary is kept (import_id None: the legacy layer)."""
    return os.path.join(imports_dir(pid), LEGACY if import_id is None else f"{int(import_id)}.json")


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _read(path):
    if not path or not os.path.isfile(path):
        return None
    v = json.loads(crypto.read_file(path))   # sealed, or a receiver's file from before encryption
    return v if isinstance(v, dict) else None


def _instant(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return str(s)
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def _by_start(x):
    t = _instant(x.get("start"))
    return (1, 0, t) if isinstance(t, str) else (0, t, "")


def merge(low, high):
    """`high` laid over `low`: its points win per (metric key, day), with their mark of a day typed in (a metric's
    "typed", #783), but over a day typed in only another typed in (#822: a weight typed in on a day the phone's scale,
    or an export, has one is the one shown, whichever came first, and undoing its save shows the scale's again), its
    workouts per key and then per start time. Either may be None. Top-level fields (updated, tz,
    last_payload...) come from `high` where it has them, but for the lists of readings (READINGS), which keep both,
    `high`'s winning per minute, source and app (#224: a reading typed in again for its minute replaces the one
    before)."""
    if not low or not high:
        return dict(high or low) if (high or low) else None
    out = {**low, **high}
    metrics, order, typed = {}, [], {}
    for src in (low, high):
        for m in src.get("metrics") or []:
            k = m.get("key")
            if k not in metrics:
                order.append(k)
                metrics[k], typed[k] = {**{f: x for f, x in m.items() if f != "typed"}, "pts": {}}, set()
            else:
                metrics[k].update({f: m[f] for f in ("name", "unit", "group") if f in m})   # high names win
            mine = set(m.get("typed") or ())   # a day typed in keeps its mark with its value (#783)
            for d, v in m.get("pts") or []:
                if d in typed[k] and d not in mine:   # typed in on Sources: the day's, over the phone's or an export's (#822)
                    continue
                metrics[k]["pts"][d] = v
                (typed[k].add if d in mine else typed[k].discard)(d)
    out["metrics"] = [{**metrics[k], "pts": [[d, v] for d, v in sorted(metrics[k]["pts"].items())],
                       **({"typed": sorted(typed[k])} if typed[k] else {})} for k in order]
    hi = list(high.get("exercise") or [])
    keys = {x["key"] for x in hi if x.get("key")}
    starts = {_instant(x.get("start")) for x in hi}
    lo = [x for x in low.get("exercise") or [] if not (x.get("key") and x["key"] in keys) and _instant(x.get("start")) not in starts]
    out["exercise"] = sorted(lo + hi, key=_by_start)
    if low.get("ecg") or high.get("ecg"):   # ECGs and irregular rhythm notifications by key (#182)
        out["ecg"] = ecg.merge(low.get("ecg"), high.get("ecg"))
    # ---- home readings and heights (#223): an export's and the app's laid together, a reading in both once
    for k, n in (("bp_readings", 3), ("temp_readings", 2)):
        if low.get(k) or high.get(k):
            out[k] = _readings(low.get(k), high.get(k), n)
    if low.get("heights") or high.get("heights"):   # [day, cm, source, unit]: one a day, high's
        by = {h[0]: h for src in (low, high) for h in src.get("heights") or [] if isinstance(h, list) and h}
        out["heights"] = [by[d] for d in sorted(by)]

    for lst, at in READINGS.items():   # readings one by one (#224): both kept, high's winning per minute, source and app
        if low.get(lst) and high.get(lst):
            ident = lambda r: (str(r[0])[:16], r[at - 1], r[at]) if isinstance(r, list) and len(r) > at else None
            mine = {ident(r) for r in high[lst]}
            out[lst] = sorted([r for r in low[lst] if ident(r) not in mine] + list(high[lst]),
                              key=lambda r: _by_start({"start": r[0] if isinstance(r, list) else ""}))
    return out


def _readings(low, high, n):
    """Two lists of home readings ([UTC time, value..., source, app]; n: how many leading fields say which reading it
    is) laid together, oldest first: a reading in both (the same minute and values, as the receiver counts them) is
    high's."""
    out, seen = [], set()
    for src in (high, low):
        for r in src or []:
            t = _instant(r[0]) if isinstance(r, list) and r else None
            if not isinstance(t, float):
                continue
            k = (int(t) // 60, *(round(v, 1) if isinstance(v, (int, float)) else None for v in r[1:n]))
            if k not in seen:
                seen.add(k)
                out.append((t, r))
    return [r for _, r in sorted(out, key=lambda x: x[0])]


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, json.dumps(obj, separators=(",", ":")).encode())


def _remove(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _target(db, pid):
    """(where the merged imports go, the profile's watch_file now)."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    if r is None:
        raise ValueError(f"No profile {pid}.")
    current, own = r["watch_file"], own_path(pid)
    return (own if not current or _same(current, own) else side_path(pid)), current


def layers(db, pid):
    """The ids of the imports that have a summary of their own, oldest first (only those whose import still exists; on a phone whose
    database may have lost one, phone.may_clear, all: what isn't merged isn't shown, nor in an export)."""
    d, ids = imports_dir(pid), []
    for n in os.listdir(d) if os.path.isdir(d) else ():
        if n.endswith(".json") and n[:-5].isdecimal():
            ids.append(int(n[:-5]))
    if not ids:
        return []
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND id IN (SELECT value FROM json_each(?))",
                                     (pid, json.dumps(ids)))}
    if config.PHONE and not live.issuperset(ids):
        from . import phone
        if not phone.may_clear():
            return sorted(live.union(ids) - (_saving(pid) - live))
    return sorted(i for i in ids if i in live)


def typed_imports(db, pid):
    """The ids of the profile's imports typed in on Sources (routes_manual)."""
    return {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND origin=?", (pid, TYPED_ORIGIN))}


def mark_typed(summary):
    """An import's summary typed in on Sources, each daily measure's days marked as typed in (its "typed", #783): a
    weight typed in is never judged as a scale's (measures.scale_left_out, store.js weightsOut), and is said as typed
    in."""
    if not summary:
        return summary
    mark = lambda m: {**m, "typed": sorted({d for d, _ in m.get("pts") or []})} if isinstance(m, dict) else m
    return {**summary, "metrics": [mark(m) for m in summary.get("metrics") or []]}


def _merged(db, pid):
    """The imports' own summaries merged, those typed in on Sources marked so (mark_typed), or None."""
    merged, mine = _read(layer_path(pid)), typed_imports(db, pid)
    for iid in layers(db, pid):
        layer = _read(layer_path(pid, iid))
        merged = merge(merged, mark_typed(layer) if iid in mine else layer)
    return merged


def _mark(pid, name):
    """A mark (STALE, SAVING) beside the imports' summaries, on the drive before what it's for is done. Sealed, as all that's kept is."""
    path = os.path.join(imports_dir(pid), name)
    os.makedirs(imports_dir(pid), exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(crypto.seal(b""))
        f.flush()
        os.fsync(f.fileno())
    crypto._sync_folder(path)
    return path


def _unmark(path):
    with contextlib.suppress(OSError):   # (one that stays does no harm: the next save or start takes it away)
        os.remove(path)


def _marks(pid, *kinds):
    """The names of these marks, and of what a failed save left, that are there."""
    d = imports_dir(pid)
    return [n for n in (os.listdir(d) if os.path.isdir(d) else ()) if n.startswith(kinds or (STALE, SAVING, UNSAVED))]


def _saving(pid):
    """The numbers of the imports being saved now, or whose save was cut short (SAVING)."""
    return {int(n[len(SAVING):]) for n in _marks(pid, SAVING) if re.fullmatch("[0-9]{1,18}", n[len(SAVING):])}


def rebuild(db, pid, prune=True):
    """Write the merged imports file again from the imports' own summaries, the days of those typed in on Sources
    marked so (mark_typed); when nothing is left, remove it (and point watch_file back at none, if it was pointed at
    it). Returns the merged summary, or None. prune: also remove the ECG samples no import lists any more (#182; an
    undo does that only once it has committed)."""
    target, current = _target(db, pid)
    merged, own = _merged(db, pid), own_path(pid)
    if prune:
        _prune_waves(pid, merged)
    if merged is None:
        _remove(target)
        if target == own and current and _same(current, own):
            db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (pid,))
        return None
    _write(target, merged)
    if target == own:
        db.execute("UPDATE profiles SET watch_file=? WHERE id=? AND watch_file IS NULL", (own, pid))
    return merged


# ---- ECG recordings' samples (#182): a file each, apart from the summary, read when a recording's drawer opens
def waves_dir(pid):
    return os.path.join(prof.profile_dir(pid), "watch", "ecg")


def _save_waves(pid, waves):
    for k, w in (waves or {}).items():
        name = ecg.file_name(k)
        raw = ecg.packed(w) if name else None   # kept packed from the child (#1186): written as it is
        if raw:
            os.makedirs(waves_dir(pid), exist_ok=True)
            crypto.write_file(os.path.join(waves_dir(pid), name), raw)


def _prune_waves(pid, merged):
    """Remove the samples of recordings no import lists any more (an import undone). Not on a phone whose database may lack an
    import (phone.may_clear)."""
    from . import phone
    d = waves_dir(pid)
    if not os.path.isdir(d) or not phone.may_clear():
        return
    keep = {ecg.file_name(e.get("key")) for e in (merged or {}).get("ecg") or [] if isinstance(e, dict)}
    for n in os.listdir(d):
        if n.endswith(".json.gz") and n not in keep:
            _remove(os.path.join(d, n))


def wave_path(db, pid, name):
    """Where a recording's samples are, by its file name's 16 hex (ecg.NAME_RE), or None: beside the profile's watch
    file (a phone receiver's, watch/receiver.py) first, then the imports'."""
    if not ecg.NAME_RE.match(name or ""):
        return None
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    dirs = ([os.path.join(os.path.dirname(r["watch_file"]), "ecg")] if r and r["watch_file"] else []) + [waves_dir(pid)]
    for d in dirs:
        p = os.path.join(d, name + ".json.gz")
        if os.path.isfile(p):
            return p
    return None


def wave(db, pid, name):
    """A recording's samples (wave_path), or None."""
    p = wave_path(db, pid, name)
    return ecg.unpack(crypto.read_file(p)) if p else None


def save_import(db, pid, summary, import_id=None):
    """Store an imported summary for the profile, replacing an earlier import's overlapping days and workouts. With
    import_id (the records import it came with, jobs.py) it is kept as that import's own, so undoing the import takes
    it away again; without, it joins the legacy layer, which can't be undone. Returns {"path", "days", "workouts"}
    (days with at least one point, in this summary), and "cycle": the cycle records kept, if any (#539)."""
    target, _ = _target(db, pid)
    _migrate_profile(db, pid)
    if config.PHONE and import_id is not None:   # before its files, until the save is committed
        saving = _mark(pid, f"{SAVING}{int(import_id)}")
        dbm.after_commit(db, lambda: _unmark(saving))
    summary = dict(summary)
    _save_waves(pid, summary.pop("ecg_waves", None))   # ECG samples (#182): files of their own, before the summary lists them
    from . import cycle_tracking   # an export's cycle records (#223): never in the summary, kept apart only while on
    cycled = cycle_tracking.save_imported(db, pid, import_id, summary.pop("cycle", None))
    if import_id is None:
        _write(layer_path(pid), merge(_read(layer_path(pid)), summary))
    else:
        _write(layer_path(pid, import_id), summary)
    rebuild(db, pid)
    # by date: a glucose meter's reading is keyed by its time (#223)
    days = {str(d)[:10] for m in summary.get("metrics") or [] for d, _ in m.get("pts") or []}
    readings = sum(len(summary.get(k) or []) for k in READINGS)   # #224
    return {"path": target, "days": len(days), "workouts": len(summary.get("exercise") or []), **ecg.counts(summary),
            **measure_counts(summary), **({"readings": readings} if readings else {}),   # (#223, #224)
            **({"cycle": cycled} if cycled else {})}   # the cycle records kept (#539: none once tracking is off)


def unseen(have, summary):
    """What of an import's summary the profile hasn't got (#497; have: what load reads, or None), for the preview's
    and the import's counts: the daily points not there with the same value, and the workouts, ECGs, readings and
    heights not there (a workout by its key or start, as merge lays them; a home reading by its minute and values, as
    the receiver counts them; the rest as they are)."""
    if not have or not summary:
        return summary
    out = dict(summary)
    old = {(m.get("key"), str(p[0])): p[1] for m in have.get("metrics") or [] if isinstance(m, dict)
           for p in m.get("pts") or [] if isinstance(p, list) and len(p) > 1}
    known = lambda key, p: isinstance(p, list) and len(p) > 1 and (key, str(p[0])) in old and old[(key, str(p[0]))] == p[1]
    out["metrics"] = []
    for m in summary.get("metrics") or []:
        pts = [p for p in m.get("pts") or [] if not known(m.get("key"), p)] if isinstance(m, dict) else []
        if pts:
            out["metrics"].append({**m, "pts": pts})
    keys = {x["key"] for x in have.get("exercise") or [] if isinstance(x, dict) and x.get("key")}
    starts = {_instant(x.get("start")) for x in have.get("exercise") or [] if isinstance(x, dict)}
    out["exercise"] = [x for x in summary.get("exercise") or [] if isinstance(x, dict)
                       and not (x.get("key") and x["key"] in keys) and _instant(x.get("start")) not in starts]
    if summary.get("ecg"):
        there = {e.get("key") for e in have.get("ecg") or [] if isinstance(e, dict)}
        out["ecg"] = [e for e in summary["ecg"] if isinstance(e, dict) and e.get("key") not in there]
    ident = lambda r: json.dumps(r, sort_keys=True)
    for k in (*READINGS, "heights"):
        if summary.get(k):
            n = {"bp_readings": 3, "temp_readings": 2}.get(k)
            if n:
                there = {key for key in (_reading_key(r, n) for r in have.get(k) or []) if key}
                out[k] = [r for r in summary[k] if _reading_key(r, n) not in there]
            else:
                there = {ident(r) for r in have.get(k) or []}
                out[k] = [r for r in summary[k] if ident(r) not in there]
    return out


def _reading_key(r, n):
    """A home reading's minute and values (_readings' identity), or None."""
    t = _instant(r[0]) if isinstance(r, list) and r else None
    return (int(t) // 60, *(round(v, 1) if isinstance(v, (int, float)) else None for v in r[1:n])) if isinstance(t, float) else None


def measure_counts(summary):
    """The home readings, glucose and heights in a summary, those it has (#223, for the import's counts): blood
    pressure and temperature readings, meter readings, days with a CGM's, and heights."""
    pts = {m.get("key"): m.get("pts") or [] for m in (summary or {}).get("metrics") or [] if isinstance(m, dict)}
    n = {"bp_readings": len((summary or {}).get("bp_readings") or []), "temp_readings": len((summary or {}).get("temp_readings") or []),
         "glucose_readings": len(pts.get("glucose_meter", [])), "cgm_days": len(pts.get("glucose_avg", [])),
         "heights": len((summary or {}).get("heights") or [])}
    return {k: v for k, v in n.items() if v}


def has_import(pid, import_id):
    """Whether that import brought watch data of its own."""
    return os.path.isfile(layer_path(pid, import_id))


EMPTY_MOST = 4096   # bytes: an import's own summary larger than this holds something (one of nothing is a few hundred)


def shows(pid, import_id):
    """(#1670) Whether that import brought watch data a viewer of the profile can see: its own summary holds something.
    An export of menstrual cycle records alone keeps a summary of nothing beside them (save_import), and a viewer isn't
    told they exist. False when it can't be read."""
    path = layer_path(pid, import_id)
    try:
        if os.path.getsize(path) > EMPTY_MOST:   # (years of an export's days aren't read only to say so)
            return True
        s = _read(path) or {}
    except (OSError, ValueError, crypto.KeyError_):
        return False
    return any(m.get("pts") for m in s.get("metrics") or [] if isinstance(m, dict)) \
        or any(isinstance(v, (list, dict)) and v for k, v in s.items() if k != "metrics")


def import_counts(pid, import_id):
    """{"watch_days", "workouts", "readings"} of what an import brought (its own summary), for the import history of
    an import with no job to say so (records typed in, #224); {} when it brought none."""
    s = _read(layer_path(pid, import_id)) or {}
    days = {d for m in s.get("metrics") or [] if not str(m.get("key") or "").startswith(READ_DAILY)   # activity only, as
            for d, _ in m.get("pts") or []}   # jobs._watch_counts (#556: a reading's day counted twice)
    out = {"watch_days": len(days), "workouts": len(s.get("exercise") or []), "readings": sum(len(s.get(k) or []) for k in READINGS)}
    return {k: v for k, v in out.items() if v}


def forget_import(db, pid, import_id):
    """Take an import's watch data away, inside the undo's transaction and after its import row is deleted: its own
    summary is set aside and the merged file rebuilt without it. Returns None when it brought none, else a function
    to call once the transaction ends: finish(True) after the commit removes what was set aside; finish(False) after
    a rollback puts it back and rebuilds again. Either rebuild takes the write lock (#938): an import saving meanwhile
    holds it from writing its summary to its commit, so the rebuild sees its row and keeps its days, rather than
    writing the merged file over its own without them."""
    path = layer_path(pid, import_id)
    if not os.path.isfile(path):
        return None
    aside = os.path.join(imports_dir(pid), f"{UNDOING}{int(import_id)}-{secrets.token_hex(4)}")
    stale = _mark(pid, STALE + secrets.token_hex(4))   # until the merged file is right again, whatever stops this
    os.replace(path, aside)
    from . import cycle_tracking   # its cycle records (#223) go with it
    cyc = cycle_tracking.imported_path(pid, import_id)
    cyc_aside = cyc + UNDOING + secrets.token_hex(4) if os.path.isfile(cyc) else None
    if cyc_aside:
        os.replace(cyc, cyc_aside)
    try:
        rebuild(db, pid, prune=False)
    except BaseException as e:
        os.replace(aside, path)
        if cyc_aside:
            os.replace(cyc_aside, cyc)
        if isinstance(e, OSError):   # (the merged file couldn't be written, so it's as it was)
            _unmark(stale)
        raise

    def gone():
        _remove(aside)
        if cyc_aside:
            _remove(cyc_aside)

    def finish(committed):
        if not committed:
            os.replace(aside, path)
            if cyc_aside and os.path.isfile(cyc_aside):   # unless tracking was turned off meanwhile
                os.replace(cyc_aside, cyc)
        elif not config.PHONE:
            gone()
        with dbm.transaction(db):   # under the write lock (#938)
            rebuild(db, pid)   # the ECG samples only the undone import listed go now (#182)
        if committed and config.PHONE:   # last there: with no room to rebuild, what was set aside has the next start do it (migrate)
            gone()
        _unmark(stale)
    return finish


def _migrate_profile(db, pid):
    """Before imports were kept apart the merged file was their only copy: it becomes the legacy layer, once."""
    if os.path.isdir(imports_dir(pid)):
        return False
    target, _ = _target(db, pid)
    have = _read(target)
    if have is None:
        return False
    _write(layer_path(pid), have)
    return True


def drop_gone(db, pid, undoing=False, first=lambda: None):
    """Remove the summaries of profile pid's imports that no longer exist (one whose saving failed after its file was
    written; demo mode's reset, #1176, each day's replaced import), and with undoing what an undo set aside (UNDOING:
    only when no undo can be running, at start-up) and the marks (STALE, SAVING). Returns whether it removed any; the
    caller rebuilds then, or gives it as first, done before any goes: they're there still if that fails."""
    d = imports_dir(pid)
    if not os.path.isdir(d):
        return False
    live = set(layers(db, pid))
    gone = [name for name in os.listdir(d) if (undoing and name.startswith((UNDOING, STALE, SAVING)))
            or (name.endswith(".json") and name[:-5].isdecimal() and int(name[:-5]) not in live)]
    if gone:
        first()
    for name in gone:
        _remove(os.path.join(d, name))
    return bool(gone)


_ASIDE = re.compile(r"\.undoing-([0-9]{1,18})-[0-9a-f]+|([0-9]{1,18})\.json\.undoing-[0-9a-f]+")   # forget_import's: a summary, cycle records


def _put_back(db, pid):
    """At start-up, when no undo can be running: what one set aside goes back to its import where that's still there, as the undo
    never committed (the app ended before). The merged file is marked for it (STALE)."""
    from . import cycle_tracking
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,))}
    for d in (imports_dir(pid), cycle_tracking.imported_dir(pid)):
        for name in os.listdir(d) if os.path.isdir(d) else ():
            m = _ASIDE.fullmatch(name)
            iid = int(m.group(1) or m.group(2)) if m else None
            if iid in live and not os.path.exists(to := os.path.join(d, f"{iid}.json")):
                if not _marks(pid, STALE):
                    _mark(pid, STALE + secrets.token_hex(4))
                os.replace(os.path.join(d, name), to)


def summaries(pid):
    """(phone mode) The files of the imports' own watch data there are, whether or not the import is."""
    from . import cycle_tracking
    return {os.path.join(d, n) for d in (imports_dir(pid), cycle_tracking.imported_dir(pid)) if os.path.isdir(d)
            for n in os.listdir(d) if n.endswith(".json") and n[:-5].isdecimal()}


def _aside(path, name=UNSAVED):
    os.replace(path, os.path.join(os.path.dirname(path), name + secrets.token_hex(4)))


def cut_short(db):
    """(phone mode) At a start where nothing may be deleted by what the database says, in migrate's place: what an undo or a save that
    the app's end cut short left."""
    for r in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        _put_back(db, r["id"])
        drop_unsaved(db, r["id"])


def drop_unsaved(db, pid, was=None):
    """(phone mode) What saves that failed left of their watch data goes, as nothing of it was saved. was: the files there were before
    the one that failed now (summaries): only what it added is taken, and never by what the database says alone, which on a damaged
    phone may lack an import that was saved. Each is first given a name that's no import's, which takes no room, so where the merged file
    can't be written now, a later save does it, or the next start (migrate). One marked as being saved (SAVING) whose import isn't
    the profile's was cut short: it goes too, or, where nothing may be deleted, it stays under such a name and is shown to nobody."""
    from . import cycle_tracking, phone
    folder = imports_dir(pid)

    def saved(iid):
        return db.execute("SELECT 1 FROM imports WHERE id=? AND profile_id=?", (iid, pid)).fetchone() is not None
    for path in summaries(pid) - was if was is not None else ():
        if saved(int(os.path.basename(path)[:-5])):   # (by another save, in the meantime)
            continue
        if os.path.dirname(path) == folder:
            _aside(path)
        else:   # (cycle records are in no merged file)
            _remove(path)
    for iid in sorted(_saving(pid)):
        if not saved(iid):
            may = phone.may_clear()
            if os.path.isfile(path := layer_path(pid, iid)):
                _aside(path, UNSAVED if may else UNSURE)
            if may:
                _remove(cycle_tracking.imported_path(pid, iid))
    if left := _marks(pid):
        rebuild(db, pid)
        for n in left:
            _remove(os.path.join(folder, n))


def pass_over(db, pid):
    """(phone mode) Before an import gets its number: one that a file of watch data has already is passed over. No import has that file, or
    the database lost it, and it must never become the new one's."""
    there = {int(os.path.basename(p)[:-5]) for p in summaries(pid)}
    last = db.execute("SELECT MAX(IFNULL((SELECT MAX(id) FROM imports), 0), IFNULL((SELECT seq FROM sqlite_sequence WHERE name='imports'), 0))").fetchone()[0]
    n = last
    while n + 1 in there:   # (one by one: a restored folder may have any number)
        n += 1
    if n > last and not db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='imports'", (n,)).rowcount:
        db.execute("INSERT INTO sqlite_sequence(name, seq) VALUES('imports', ?)", (n,))


def migrate(db):
    """At start-up: move each profile's imported watch file from before #24 into its legacy layer, put back what an undo
    that never committed set aside (_put_back), and drop the
    summaries of imports that no longer exist (one whose saving failed after its file was written, an undo stopped
    before it tidied up), rebuilding those profiles' merged files; and once, those with imports typed in, whose days
    merged before #783 weren't marked as typed in. Returns how many profiles were migrated."""
    n, mark = 0, not dbm.meta_get(db, TYPED_MARKED)
    for r in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        pid = r["id"]
        n += _migrate_profile(db, pid)
        _put_back(db, pid)
        _tidy_cycle(db, pid)   # (#223)
        d = imports_dir(pid)
        if not os.path.isdir(d):
            continue
        if not drop_gone(db, pid, undoing=True, first=lambda: rebuild(db, pid)) and mark and set(layers(db, pid)) & typed_imports(db, pid):
            rebuild(db, pid)
    if mark:
        dbm.meta_set(db, TYPED_MARKED, "1")
    return n


def _tidy_cycle(db, pid):
    """At start-up: drop the cycle records (#223) of imports that no longer exist, and of an undo stopped half-way."""
    from . import cycle_tracking
    d = cycle_tracking.imported_dir(pid)
    names = os.listdir(d) if os.path.isdir(d) else []
    ids = [int(x[:-5]) for x in names if x.endswith(".json") and x[:-5].isdecimal()]
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND id IN (SELECT value FROM json_each(?))",
                                     (pid, json.dumps(ids)))} if ids else set()
    for x in names:
        if not (x.endswith(".json") and x[:-5].isdecimal() and int(x[:-5]) in live):
            _remove(os.path.join(d, x))


def _unmerged(pid):
    """(phone mode) Whether the merged file may not be what the imports have (a mark is there): load merges them as it reads, as a full
    phone can't write it. A server's start does (migrate)."""
    return config.PHONE and bool(_marks(pid))


def exists(db, pid):
    """Whether the profile has a watch summary for load to read (#477: one with nothing imported is shown as records),
    without reading it."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    return r is not None and (any(p and os.path.isfile(p) for p in (r["watch_file"], side_path(pid))) or _unmerged(pid) and _merged(db, pid) is not None)


def has(db, pid):
    """Whether the profile has watch or scale data, cheaply: its watch file or an import kept beside it is there (load
    reads them; #1103: a tab with nothing in it gives its place in a phone's bar)."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    return r is not None and (any(p and os.path.isfile(p) for p in (r["watch_file"], side_path(pid))) or _unmerged(pid) and _merged(db, pid) is not None)


def stamp(db, pid):
    """(#1669) What says the profile's watch summary changed, without reading it: for its watch file and the import
    kept beside it, (path, st_mtime_ns, st_size), or (path, None, None) when there's none; () for no such profile."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    if r is None:
        return ()
    out = ()
    for p in (r["watch_file"], side_path(pid)):
        try:
            st = os.stat(p) if p else None
        except OSError:
            st = None
        out += ((p, st.st_mtime_ns, st.st_size) if st else (p, None, None),)
    if _unmerged(pid):   # (and then the imports' own)
        out += tuple(sorted(os.listdir(imports_dir(pid))))
    return out


def load(db, pid, left=None):
    """What the Health tab reads: the profile's watch file with any import kept beside it merged in (the watch
    file winning, but over a day typed in on Sources, #822), or None when there is neither. A field that holds another
    kind of value than its readers take is left out (kinds.read, with left)."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    if r is None:
        return None
    current, side = r["watch_file"], side_path(pid)
    read = _read
    if _unmerged(pid):
        merged, (target, _) = _merged(db, pid), _target(db, pid)
        read = lambda p: merged if _same(p, target) else _read(p)   # noqa: E731
        current = current or target
    base = kinds.read("watch", read(current), left)
    extra = None if current and _same(current, side) else kinds.read("watch", read(side), left)
    return merge(extra, base)
