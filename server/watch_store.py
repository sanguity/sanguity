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

Activity data is optional to all the rest. On a phone, where nobody can repair a file by hand, one that's damaged, cut short, gone or
can't be read stops nothing: load gives what can be read (_best) and says when that isn't all (lacks). There the merged file says
which imports it's made of (MADE_OF), and it's used only where each of those is the profile's own and was saved, so what an undo or a save that
stopped half-way left never shows. It's written only once those are committed, and only where nothing is lost by it (Unread). What can't be done now
is left for the next save or start, on a server's start too.
"""
import contextlib, errno, json, logging, os, re, secrets, sqlite3, stat, zlib
from datetime import datetime, timezone

from . import config, crypto, db as dbm, ecg, kinds, profiles as prof

SIDE = "apple-health.json"
LEGACY = "legacy.json"   # imported before imports were kept apart, or with no import id: not undoable
UNDOING = ".undoing-"     # a summary set aside by an undo that has not committed yet (forget_import)
UNSAVED = UNDOING + "unsaved-"   # (phone mode) one of a save that failed (drop_unsaved)
UNSURE = UNDOING + "unsure-"     # (phone mode) one that may never have been saved, on a phone where nothing may be deleted: shown nowhere
STALE = ".stale-"         # a mark: the merged file may lack something, as an undo stopped or failed half-way. The next start merges again
SAVING = ".saving-"       # (phone mode) a mark: the import of this number is being saved; without that import, its summary never was
MADE_OF = "made_of"       # (phone mode) in the merged file: the numbers of the imports it's made of, 0 for the legacy layer
# lists of readings one by one, [time, value(s)..., source, app] (the phone's, watch/receiver.py #180 #184; typed in
# at home, app "Typed in", manual_items.py #224): list -> where its app is in a row
READINGS = {"bp_readings": 5, "temp_readings": 3, "glucose_readings": 3, "spo2_readings": 3}
# the daily summaries of readings, counted on their own (measure_counts): home blood pressure and body temperature
# (apple_health.VITALS_META, the receiver's too) and glucose, not days of activity data (#534, #556)
READ_DAILY = ("bp_", "body_temp", "glucose_")
TYPED_ORIGIN = "manual"   # imports.origin of records typed in on Sources (routes_manual.NAME)
TYPED_MARKED = "watch.typed"   # the meta key once every merged file marks the days typed in (#783; migrate)
REPAIR = "watch.typed"   # (repairs.py's name) what migrate passed over, as it couldn't be read or written
# what a file that's damaged, or can't be read or written, raises as it's opened, merged and put away
BAD = (OSError, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, RecursionError, EOFError, zlib.error, crypto.KeyError_)
log = logging.getLogger("sanguity")

_lacking = set()   # (phone mode) the profiles of whose watch data something couldn't be read, when it last was (lacks)


class Unread(ValueError):
    """(phone mode) An import's own watch data can't be read, and what's asked for would lose some of it."""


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
    """The summary at path, None where there's no such file. One that can't be looked at (its folder can't be entered) raises, as one
    that can't be read: taken for none, it would be merged as nothing, and what it alone lists removed."""
    if not path:
        return None
    try:
        data = crypto.read_file(path)
    except FileNotFoundError:
        return None
    v = json.loads(data)   # sealed, or a receiver's file from before encryption
    return v if isinstance(v, dict) else None


def _shown(path):
    """_read for a page, which removes nothing: None too where it can't be looked at."""
    return _read(path) if path and os.path.isfile(path) else None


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


@contextlib.contextmanager
def _writing():
    """A write, rename or removal of watch data, or a look into its folders: its OSError says that it's one, as a server's
    start passes over only a file that can't be read (_unwritten)."""
    try:
        yield
    except OSError as e:
        e.writing = True
        raise


def _unwritten(e):
    """Whether e stops a server's start all the same."""
    return not config.PHONE and getattr(e, "writing", False)


def _write(path, obj):
    data = json.dumps(obj, separators=(",", ":")).encode()
    with _writing():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, data)


def _remove(path):
    try:
        with _writing():
            os.remove(path)
    except FileNotFoundError:
        pass


def _clear(path, why=None):
    """What nothing needs any more, away. On a server one that can't be raises; on a phone it's left for the next time.
    Returns whether it's gone; why: a list the error of one that isn't is added to."""
    try:
        _remove(path)
    except OSError as e:
        if not config.PHONE:
            raise
        log.error("a file of watch data couldn't be removed: %s", type(e).__name__)
        if why is not None:
            why.append(e)
        return False
    return True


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
    return _live(db, pid, _listed(imports_dir(pid)))


def _live(db, pid, names):
    """layers' of a folder with these names in it."""
    ids = _numbers(names) - {0}
    if not ids:
        return []
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND id IN (SELECT value FROM json_each(?))",
                                     (pid, json.dumps(sorted(ids))))}
    if config.PHONE and not live.issuperset(ids):
        from . import phone
        if not phone.may_clear():
            return sorted(live | ids - _saving(names) - _undone(db, pid))   # (undone: one whose file couldn't be set aside)
    return sorted(ids & live)


def _undone(db, pid):
    """(phone mode) The numbers of the profile's imports that were undone, none where that list is damaged: what may be the person's is shown rather than lost."""
    from . import phone_damage
    try:
        return {r[0] for r in db.execute("SELECT import_id FROM import_undos NOT INDEXED WHERE profile_id=?", (pid,))}   # (a wrong index could lack one)
    except sqlite3.DatabaseError as e:
        if phone_damage.passing(e):
            raise
        return set()


def _lost(db, pid, ids):
    """(phone mode) Which of these numbers, named by a merged file, are of imports whose row the database lost: nobody has it, and it wasn't undone."""
    from . import phone
    if not ids or phone.may_clear():
        return set()
    return {i for i in ids if 0 < i < 1 << 63 and not db.execute("SELECT 1 FROM imports WHERE id=?", (i,)).fetchone()} - _undone(db, pid)


def _own(db, pid):
    """Whether any import kept apart has watch data of its own here."""
    return os.path.isfile(layer_path(pid)) or bool(layers(db, pid))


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
    with _writing():
        os.makedirs(imports_dir(pid), exist_ok=True)
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                f.write(crypto.seal(b""))
                f.flush()
                os.fsync(f.fileno())
        except BaseException:   # weakened: raised again (no room for what's in it: an empty one would count as a damaged file)
            _unmark(path)
            raise
        crypto._sync_folder(path)
    return path


def _unmark(path):
    with contextlib.suppress(OSError):   # (one that stays does no harm: the next save or start takes it away)
        os.remove(path)


def _marks(pid, *kinds):
    """The names of these marks, and of what a failed save left, that are there."""
    return [n for n in _listed(imports_dir(pid)) if n.startswith(kinds or (STALE, SAVING, UNSAVED))]


def _listed(d):
    """The names in a folder of watch data, none where it isn't there; in phone mode none where it can't be read now, either: nothing
    may be taken for gone by that (_names)."""
    try:
        return _names(d)
    except OSError:
        if not config.PHONE:
            raise
        return []


def _names(d):
    """The names in a folder of watch data, none where it isn't there. Raises OSError where that can't be told now."""
    try:
        with _writing():
            return os.listdir(d)
    except (FileNotFoundError, NotADirectoryError):
        return []


def _there(path):
    """Whether there's a file at path. Raises OSError where that can't be told, as its folder can't be entered."""
    try:
        with _writing():
            return stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _shut(pid):
    """(a server) Whether the folder watch data's folders are in can't be entered, so that nothing can be told of any of it. A start and
    an undo go on past that, as ever, and leave all of it as it is."""
    try:
        os.stat(imports_dir(pid))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return not config.PHONE
    return False


def _look_in(db):
    """A server's start, before it touches anyone's watch data: raises OSError where a profile's folder of it is there and can't be listed
    or entered. That's no damaged file to pass over: backups would lack all that's in it, and what isn't seen there looks gone."""
    from . import cycle_tracking
    for (pid,) in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        if _shut(pid):
            continue
        for d in (imports_dir(pid), cycle_tracking.imported_dir(pid)):
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                if os.listdir(d):   # (an empty one has nothing to miss)
                    os.stat(os.path.join(d, os.curdir))   # (listing alone doesn't enter it)


def _opened(path):
    """(phone mode) The summary at path; None where there's none that can be read. A phone that's out of memory or open files says nothing of it."""
    try:
        return _read(path)
    except BAD as e:
        if isinstance(e, OSError) and e.errno in (errno.ENOMEM, errno.EMFILE, errno.ENFILE):
            raise
        return None


def _numbers(names):
    return {0 if n == LEGACY else int(n[:-5]) for n in names if n == LEGACY or n.endswith(".json") and n[:-5].isdecimal()}


def _best(db, pid, again=False, also=()):
    """(phone mode) (the imports' watch data merged, as far as it can be read; the numbers of the imports in it; whether that's all they brought).
    From the merged file where it's of the profile's own imports alone and has each: theirs, and saved, by the database and the marks (layers), or lost by a
    damaged one (_lost), whatever stopped half-way. Else from the imports' own files, but where one of those can't be read and the merged
    file has it, from that and the others.
    again: from their own wherever they can be, to write it anew. also: the numbers of imports whose row is gone in this transaction, taken as here."""
    target, current = _target(db, pid)
    try:
        names, listed = _names(imports_dir(pid)), True
    except OSError:
        names, listed = [], False
    files, theirs = _numbers(names), {0, *also, *(r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)))}
    if not files <= theirs:
        theirs |= set(_live(db, pid, names))
    files &= theirs
    have, bad, mine = _opened(target), set(), typed_imports(db, pid)
    of = have.pop(MADE_OF, None) if have else None
    if have is not None and of is None and not any(n.startswith((STALE, SAVING, UNSAVED)) for n in names):   # (one from before that was noted)
        of = sorted(files)
    of = set(of) if isinstance(of, list) and all(type(i) is int for i in of) else None
    if of is not None and not of <= theirs | _lost(db, pid, of - theirs):
        of = None
    if of is not None and of >= files and not (again and of == files):
        return have, of, True

    def laid(on, ids, top=-1):
        for i in sorted(ids):
            layer = _opened(layer_path(pid, i or None))
            try:
                if layer is None:
                    raise Unread
                layer.pop(MADE_OF, None)   # (a file from elsewhere may say anything)
                layer = mark_typed(layer) if i in mine else layer
                on = kinds.read("watch", layer) if on is None else merge(on, layer) if i > top else merge(layer, on)
            except BAD:
                bad.add(i)
        return on
    if of is None or of <= files:
        got = laid(None, files)
        if of is None:
            some = current or names or os.path.lexists(target)   # (else nothing was ever there)
            return got, files - bad, listed and not bad and not (some and _brought(db, pid, theirs - files))
        if not bad:
            return got, files, True
        bad.clear()
    got = laid(have, files - of, max(of, default=-1))   # (some of it is in the merged file alone)
    return got, of | files - bad, not bad


_COUNTS = ("watch_days", "workouts", "ecgs", "rhythm", "bp_readings", "temp_readings", "glucose_readings", "cgm_days", "heights")   # those of jobs._watch_counts


def _brought(db, pid, ids):
    """(phone mode) Whether one of these imports brought watch data, by what its job says."""
    for iid, summary in db.execute("SELECT import_id, summary FROM jobs WHERE profile_id=? AND state='done' AND import_id IS NOT NULL", (pid,)).fetchall():
        with contextlib.suppress(*BAD):
            if iid in ids and any(map((json.loads(crypto.dec(summary)).get("counts") or {}).get, _COUNTS)):
                return True
    return False


def lacks(pid):
    """(phone mode) Whether something of what load last read of the profile's couldn't be."""
    return pid in _lacking


def whole(db, pid):
    """(phone mode) Whether all of the profile's watch data that's here can be read, the one way or the other."""
    load(db, pid)
    return not lacks(pid)


def _saving(names):
    """The numbers of the imports being saved now, or whose save was cut short (SAVING), by the names in the folder."""
    return {int(n[len(SAVING):]) for n in names if n.startswith(SAVING) and re.fullmatch("[0-9]{1,18}", n[len(SAVING):])}


def rebuild(db, pid, prune=True):
    """Write the merged imports file again from the imports' own summaries, the days of those typed in on Sources
    marked so (mark_typed); when nothing is left, remove it (and point watch_file back at none, if it was pointed at
    it). Returns the merged summary, or None. prune: also remove the ECG samples no import lists any more (#182; an
    undo does that only once it has committed). On a phone Unread where something in it can't be read any more: the merged file stays as it is,
    as it may be the only one that has it."""
    target, current = _target(db, pid)
    if config.PHONE:
        merged, of, all_ = _best(db, pid, again=True)
        if not all_:
            raise Unread("Some of the watch data couldn't be read, so it wasn't merged again.")
    else:
        merged = _merged(db, pid)
    own = own_path(pid)
    if prune:
        _prune_waves(pid, merged, db)
    if merged is None:
        _remove(target)
        if target == own and current and _same(current, own):
            db.execute("UPDATE profiles SET watch_file=NULL WHERE id=?", (pid,))
        return None
    _write(target, {**merged, MADE_OF: sorted(of)} if config.PHONE else merged)
    if target == own:
        db.execute("UPDATE profiles SET watch_file=? WHERE id=? AND watch_file IS NULL", (own, pid))
    return merged


def _merged_again(db, pid, why=None):
    """rebuild, or False where it can't be done now, as an import's own file can't be read or there's no room: that stops neither a start nor
    what's done for the others. The marks and what was set aside stay, for the next time. why: a list the error is added to."""
    try:
        rebuild(db, pid)
    except BAD as e:
        if _unwritten(e):
            raise
        log.error("profile %s: its watch data couldn't be merged again: %s", pid, type(e).__name__)
        if why is not None:
            why.append(e)
        return False
    return True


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


def _prune_waves(pid, merged, db=None):
    """Remove the samples of recordings no import lists any more (an import undone). Not on a phone whose database may lack an
    import (phone.may_clear)."""
    from . import phone
    d = waves_dir(pid)
    if not os.path.isdir(d) or not phone.may_clear():
        return
    keep = {ecg.file_name(e.get("key")) for e in (merged or {}).get("ecg") or [] if isinstance(e, dict)}
    gone = [n for n in _listed(d) if n.endswith(".json.gz") and n not in keep]
    if gone and (db is None or prof.tables_sound(db, "imports")):   # (db: an import it doesn't give may list one)
        for n in gone:
            _clear(os.path.join(d, n))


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
    """A recording's samples (wave_path), or None; so too on a phone where they can't be read."""
    p = wave_path(db, pid, name)
    try:
        return ecg.unpack(crypto.read_file(p)) if p else None
    except BAD:
        if not config.PHONE:
            raise
        return None


def save_import(db, pid, summary, import_id=None):
    """Store an imported summary for the profile, replacing an earlier import's overlapping days and workouts. With
    import_id (the records import it came with, jobs.py) it is kept as that import's own, so undoing the import takes
    it away again; without, it joins the legacy layer, which can't be undone. Returns {"path", "days", "workouts"}
    (days with at least one point, in this summary), and "cycle": the cycle records kept, if any (#539)."""
    target, _ = _target(db, pid)
    _migrate_profile(db, pid)
    if config.PHONE and import_id is not None:   # before its files, until the save is committed
        saving = _mark(pid, f"{SAVING}{int(import_id)}")
    summary = dict(summary)
    _save_waves(pid, summary.pop("ecg_waves", None))   # ECG samples (#182): files of their own, before the summary lists them
    from . import cycle_tracking   # an export's cycle records (#223): never in the summary, kept apart only while on
    cycled = cycle_tracking.save_imported(db, pid, import_id, summary.pop("cycle", None))
    if import_id is None:
        _write(layer_path(pid), merge(_read(layer_path(pid)), summary))
    else:
        _write(layer_path(pid, import_id), summary)
    if config.PHONE and import_id is not None:   # (the merged file has only what's saved: what a save that fails after this wrote is in it at no time)
        dbm.after_commit(db, lambda: _saved(db, pid, saving))
    else:
        rebuild(db, pid)
    # by date: a glucose meter's reading is keyed by its time (#223)
    days = {str(d)[:10] for m in summary.get("metrics") or [] for d, _ in m.get("pts") or []}
    readings = sum(len(summary.get(k) or []) for k in READINGS)   # #224
    return {"path": target, "days": len(days), "workouts": len(summary.get("exercise") or []), **ecg.counts(summary),
            **measure_counts(summary), **({"readings": readings} if readings else {}),   # (#223, #224)
            **({"cycle": cycled} if cycled else {})}   # the cycle records kept (#539: none once tracking is off)


def _saved(db, pid, saving):
    """(phone mode) Once an import's save is committed: its mark is one that the merged file lacks it, until that's written."""
    stale = os.path.join(imports_dir(pid), STALE + secrets.token_hex(4))
    try:
        os.replace(saving, stale)
        with dbm.step(db):
            done = _merged_again(db, pid)
    except (OSError, sqlite3.Error) as e:   # (saved all the same: load merges them as it reads)
        log.error("saved watch data couldn't be merged: %s", type(e).__name__)
        return
    if done:
        _unmark(stale)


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
    except (OSError, ValueError, crypto.KeyError_) + ((RecursionError,) if config.PHONE else ()):
        return False
    return any(m.get("pts") for m in s.get("metrics") or [] if isinstance(m, dict)) \
        or any(isinstance(v, (list, dict)) and v for k, v in s.items() if k != "metrics")


def import_counts(pid, import_id):
    """{"watch_days", "workouts", "readings"} of what an import brought (its own summary), for the import history of
    an import with no job to say so (records typed in, #224); {} when it brought none, or on a phone where that can't be read."""
    if config.PHONE:
        s = kinds.read("watch", _opened(layer_path(pid, import_id))) or {}
    else:
        s = _shown(layer_path(pid, import_id)) or {}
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
    if config.PHONE:
        return _forget_on_phone(db, pid, int(import_id), path)
    if _shut(pid) or not _there(path):   # (shut: the next start that can look removes it, as its import is gone)
        return None
    from . import cycle_tracking   # its cycle records (#223) go with it
    cyc = cycle_tracking.imported_path(pid, import_id)
    cyc_aside = cyc + UNDOING + secrets.token_hex(4) if _there(cyc) else None   # (looked at before anything is moved)
    others = layers(db, pid)   # (its row is gone already)
    aside = os.path.join(imports_dir(pid), f"{UNDOING}{int(import_id)}-{secrets.token_hex(4)}")
    target, was = _target(db, pid)[0], None
    with contextlib.suppress(OSError), open(target, "rb") as f:   # as it is: where the undo doesn't go through and an import's own file can't be read, it's all that has it
        was = f.read()
    stale = None   # (a server's undo goes on where there's no room for it, as the last import's only removes files)
    with contextlib.suppress(OSError):
        stale = _mark(pid, STALE + secrets.token_hex(4))   # until the merged file is right again, whatever stops this

    def back():
        for now, to in ((aside, path), (cyc_aside, cyc)):
            with contextlib.suppress(FileNotFoundError):   # (not moved yet, or tracking was turned off meanwhile)
                if now:
                    os.replace(now, to)
    try:
        os.replace(path, aside)
        if cyc_aside:
            os.replace(cyc, cyc_aside)
        rebuild(db, pid, prune=False)
    except BaseException as e:
        back()
        if stale and isinstance(e, BAD):   # (an import's file couldn't be read, or the merged one written: that's as it was)
            _unmark(stale)
        raise

    def finish(committed):
        if not committed:
            back()
        else:
            _remove(aside)
            if cyc_aside:
                _remove(cyc_aside)
        with dbm.transaction(db):   # under the write lock (#938)
            try:
                rebuild(db, pid)   # the ECG samples only the undone import listed go now (#182)
            except BAD as e:
                # the import that stays can't be read: only the merged file as it was has what it brought. Not where another was saved
                # or undone meanwhile, which that lacks or still has
                if committed or getattr(e, "writing", False) or was is None or layers(db, pid) != sorted([*others, int(import_id)]):
                    raise
                crypto.write_file(target, crypto.unseal(was))
        if stale:
            _unmark(stale)
    return finish


def _forget_on_phone(db, pid, iid, path):
    """forget_import's in phone mode. The merged file isn't written before the undo is committed: with it as it was, nothing is lost by one that
    doesn't go through. Raises Unread, with all as it was, where something shown now of the other imports couldn't be afterwards."""
    from . import cycle_tracking
    here = os.path.isfile(path)
    if not here and iid not in ((_opened(_target(db, pid)[0]) or {}).get(MADE_OF) or ()):
        return None
    _, before, _ = _best(db, pid, also=(iid,))
    moved, stale = [], None
    with contextlib.suppress(OSError):   # (no room for it: what's set aside says it too)
        stale = _mark(pid, STALE + secrets.token_hex(4))   # until the merged file is right again

    def back():
        for was, now in moved:
            if os.path.isfile(now):   # (cycle records are gone once tracking was turned off meanwhile)
                os.replace(now, was)
        if stale:
            _unmark(stale)

    def aside(was, now):
        os.replace(was, now)
        moved.append((was, now))
    try:
        if here:
            aside(path, os.path.join(imports_dir(pid), f"{UNDOING}{iid}-{secrets.token_hex(4)}"))
        cyc = cycle_tracking.imported_path(pid, iid)
        if os.path.isfile(cyc):
            aside(cyc, cyc + UNDOING + secrets.token_hex(4))
        if before - {iid} - _best(db, pid)[1]:
            raise Unread("Some of the other imports' watch data couldn't be read, so nothing was undone.")
    except BaseException:   # weakened: raised again, with all as it was
        back()
        raise

    def finish(committed):
        if not committed:
            return back()
        with dbm.transaction(db):   # under the write lock (#938)
            if not _merged_again(db, pid):   # (undone all the same: what was set aside has the next start do it)
                return None
        for _, now in moved:
            _clear(now)
        if stale:
            _unmark(stale)
    return finish


def _migrate_profile(db, pid):
    """Before imports were kept apart the merged file was their only copy: it becomes the legacy layer, once."""
    if os.path.isdir(imports_dir(pid)):
        return False
    target, _ = _target(db, pid)
    have = _opened(target) if config.PHONE else _read(target)
    if have is None or config.PHONE and MADE_OF in have:   # (a phone's whose imports' own files are gone: it says itself whose it is)
        return False
    _write(layer_path(pid), have)
    return True


def drop_gone(db, pid, undoing=False, first=lambda: None, why=None):
    """Remove the summaries of profile pid's imports that no longer exist (one whose saving failed after its file was
    written; demo mode's reset, #1176, each day's replaced import), and with undoing what an undo set aside (UNDOING:
    only when no undo can be running, at start-up) and the marks (STALE, SAVING). Returns whether there were any; the
    caller rebuilds then, or gives it as first, done before any goes: they're there still if that fails, or gives False.
    why: _clear's. At a server's start a summary of no import's loses its number at once, which needs no room: where the
    rest can't be done now, the next import, which may get that number, mustn't find it."""
    d = imports_dir(pid)
    names = _names(d)
    unsaved, start = _gone(db, pid, names), undoing and not config.PHONE
    if start:
        with _writing():
            unsaved = [_aside(os.path.join(d, n)) for n in unsaved]
    gone = unsaved + [n for n in names if undoing and n.startswith((UNDOING, STALE, SAVING))]
    if any(n.startswith(UNDOING) for n in gone) and not prof.tables_sound(db, "imports"):   # (its import may be there)
        gone = [n for n in gone if not n.startswith(UNDOING)]
    if gone and first() is False:
        return True
    if start:
        gone += [n for n in _marks(pid, STALE) if n not in gone]   # (_made_room's)
    for name in gone:
        _clear(os.path.join(d, name), why)
    return bool(gone)


def _gone(db, pid, names):
    """Of these names in the profile's imports folder, those of summaries kept for imports that don't exist."""
    live = set(_live(db, pid, names))
    gone = [n for n in names if n.endswith(".json") and n[:-5].isdecimal() and int(n[:-5]) not in live]
    return gone if not gone or prof.tables_sound(db, "imports") else []


_ASIDE = re.compile(r"\.undoing-([0-9]{1,18})-[0-9a-f]+|([0-9]{1,18})\.json\.undoing-[0-9a-f]+")   # forget_import's: a summary, cycle records


def _put_back(db, pid):
    """At start-up, when no undo can be running: what one set aside goes back to its import where that's still there, as the undo
    never committed (the app ended before). A server's merged file is marked for it (STALE). Cycle records go back only where
    tracking is on: what's deleted since stays deleted. Returns how many files went back."""
    from . import cycle_tracking
    n = 0
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,))}
    for d in (imports_dir(pid), cycle_tracking.imported_dir(pid)):
        for name in _names(d):   # (one that can't be listed isn't empty: what comes next would delete what's in it)
            m = _ASIDE.fullmatch(name)
            iid = int(m.group(1) or m.group(2)) if m else None
            if m and m.group(2) and (cycle_tracking.unreadable(db, pid) or not cycle_tracking.is_on(db, pid)):
                continue
            if iid in live and not _there(to := os.path.join(d, f"{iid}.json")):
                if not config.PHONE and not _marks(pid, STALE):
                    try:
                        _mark(pid, STALE + secrets.token_hex(4))
                    except OSError as e:
                        if not _no_room(e) or not _made_room(db, pid):   # (which leaves one)
                            raise
                with _writing():
                    os.replace(os.path.join(d, name), to)
                n += 1
    return n


def summaries(pid):
    """(phone mode) The files of the imports' own watch data there are, whether or not the import is; None where that can't be told now."""
    from . import cycle_tracking
    try:
        return {os.path.join(d, n) for d in (imports_dir(pid), cycle_tracking.imported_dir(pid))
                for n in _names(d) if n.endswith(".json") and n[:-5].isdecimal()}
    except OSError:
        return None


def _aside(path, name=UNSAVED):
    name += secrets.token_hex(4)
    os.replace(path, os.path.join(os.path.dirname(path), name))
    return name


def _made_room(db, pid):
    """At a server's start with no room for a write: what belongs to no import goes, as nothing can need it. A mark (STALE) stays, so that
    the merge is made at the next start where it can't be now: made of one of them, as a new file needs room too. Returns whether there was any."""
    d, live = imports_dir(pid), {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,))}
    names = _names(d)
    those = _gone(db, pid, names) + [n for n in names if n.startswith(UNSAVED) or (m := _ASIDE.fullmatch(n)) and m[1] and int(m[1]) not in live]
    if not those or not prof.tables_sound(db, "imports"):
        return False
    if not _marks(pid, STALE):
        with _writing():
            os.replace(os.path.join(d, those.pop()), mark := os.path.join(d, STALE + secrets.token_hex(4)))
            os.truncate(mark, 0)
            crypto._sync_folder(mark)
    for n in those:
        _remove(os.path.join(d, n))
    return True


def _no_room(e):
    from . import cycle_tracking
    return not config.PHONE and isinstance(e, OSError) and e.errno in cycle_tracking.NO_SPACE


def cut_short(db):
    """(phone mode) At a start where nothing may be deleted by what the database says, in migrate's place: what an undo or a save that
    the app's end cut short left."""
    for (pid,) in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        if _passing_over(pid, lambda: _put_back(db, pid)):
            _passing_over(pid, lambda: drop_unsaved(db, pid))
        _made_whole(db, pid)


def _passing_over(pid, do, why=None):
    """At a start: whether do() could be done of this profile's watch data (it says False where it couldn't, having said why).
    What can't be now is passed over, for the next start: it stops neither this one nor what's done for the others. why: a
    list the error is added to."""
    try:
        return do() is not False
    except BAD as e:
        if _unwritten(e):
            raise
        log.error("profile %s: its watch data couldn't be put right at the start: %s", pid, type(e).__name__)
        if why is not None:
            why.append(e)
        return False


def _made_whole(db, pid):
    """(phone mode) At a start: a merged file that's damaged or gone is made again of the imports' own."""
    if not config.PHONE or not _own(db, pid):
        return
    try:
        if crypto.file_is_encrypted(target := _target(db, pid)[0]):
            crypto.read_file(target)
            return
    except BAD:
        pass
    _merged_again(db, pid)


def drop_unsaved(db, pid, was=None):
    """(phone mode) What saves that failed left of their watch data goes, as nothing of it was saved. was: the files there were before
    the one that failed now (summaries): only what it added is taken, and never by what the database says alone, which on a damaged
    phone may lack an import that was saved; None where that couldn't be told, and what it wrote goes by its mark alone.
    Each is first given a name that's no import's, which takes no room, so where the merged file can't be written now, a later save does it, or the next
    start (migrate). One marked as being saved (SAVING) whose import isn't the profile's was cut short: it goes too, or, where nothing may be deleted, it stays under such a name and is shown to nobody."""
    from . import cycle_tracking, phone
    folder = imports_dir(pid)

    def saved(iid):
        return db.execute("SELECT 1 FROM imports WHERE id=? AND profile_id=?", (iid, pid)).fetchone() is not None
    for path in (summaries(pid) or set()) - was if was is not None else ():
        if saved(int(os.path.basename(path)[:-5])):   # (by another save, in the meantime)
            continue
        if os.path.dirname(path) == folder:
            _aside(path)
        else:   # (cycle records are in no merged file)
            _remove(path)
    for iid in sorted(_saving(_listed(folder))):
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


FAR = 1 << 40   # no phone has had as many imports: a number past it is damage. Far below phone_backup._MOST, past which no backup is brought back


def _named(db, table, column, where="", how=""):
    """The highest number up to FAR in that column of the table, and each one past it."""
    of = f'FROM "{table}" {how} WHERE {where}typeof("{column}")=\'integer\' AND "{column}"'
    return {r[0] for r in db.execute(f'SELECT MAX("{column}") {of} BETWEEN 1 AND {FAR} UNION ALL SELECT DISTINCT "{column}" {of} > {FAR}') if r[0]}


def _named_anywhere(db):
    """(phone mode) _named's of each column that names an import, by the schema. A damaged table is asked by its rows and by an index, and what neither
    says is passed over; a phone that's busy, full or out of memory keeps its error."""
    from . import phone_damage
    out = set()
    for table, column in db.execute("""SELECT m.name, c.name FROM sqlite_master m, pragma_table_info(m.name) c WHERE m.type='table' AND (c.name='import_id'
                                       OR c.name IN (SELECT "from" FROM pragma_foreign_key_list(m.name) WHERE "table"='imports'))""").fetchall():
        for how in ("", "NOT INDEXED"):
            try:
                out |= _named(db, table, column, how=how)
            except sqlite3.DatabaseError as e:
                if phone_damage.passing(e):
                    raise
                log.error("a table couldn't be asked for the imports it names: %s", type(e).__name__)
    return out


def new_number(db, pid):
    """(phone mode) The number of the profile's next import: after the highest there has been, and none that a file of watch data has. No import has
    that file, or the database lost it, and it must never become the new one's. On a phone that lost something, or its count, after every number that any
    table still names too, and none of anyone's files or merged ones (_lost): one given again would have its undo take what's another import's."""
    from . import cycle_tracking, phone
    counted = _named(db, "sqlite_sequence", "seq", "name='imports' AND ")
    named, pids = counted | _named(db, "imports", "id"), [pid]
    damaged = not phone.may_clear() or not any(n <= FAR for n in counted)
    if damaged:
        named |= _named_anywhere(db)
        pids = [r[0] for r in db.execute("SELECT id FROM profiles")]
    there = {n for n in named if n > FAR}
    for p in pids:
        files = summaries(p)
        there |= {int(os.path.basename(x)[:-5]) for x in files or ()} | _saving(_listed(imports_dir(p)))
        if files is None or damaged:
            of = (_opened(_target(db, p)[0]) or {}).get(MADE_OF)
            there |= {i for i in of if type(i) is int} if isinstance(of, list) else set()
        # (and one whose data an undo set aside: the merged file may have it still)
        there |= {int(m[1] or m[2]) for d in (imports_dir(p), cycle_tracking.imported_dir(p)) for n in _listed(d) if (m := _ASIDE.fullmatch(n))}
    n = max((n for n in named if n <= FAR), default=0) + 1
    while n in there:   # (one by one: a restored folder may have any number)
        n += 1
    return n


def migrate(db):
    """At start-up: move each profile's imported watch file from before #24 into its legacy layer, put back what an undo
    that never committed set aside (_put_back), and drop the
    summaries of imports that no longer exist (one whose saving failed after its file was written, an undo stopped
    before it tidied up), rebuilding those profiles' merged files; and once, those with imports typed in, whose days
    merged before #783 weren't marked as typed in. A server with no room for a merge that a mark alone still asks for goes on
    without it, as a mark is no more than that. Returns how many profiles were migrated. What couldn't be done for want
    of room is noted as owed (a later start can finish it), and a profile with anything else that couldn't as left."""
    from . import cycle_tracking, repairs
    if not config.PHONE:
        _look_in(db)
    n, mark, all_, left, owed = 0, not dbm.meta_get(db, TYPED_MARKED), True, [], False
    for (pid,) in db.execute("SELECT id FROM profiles ORDER BY id").fetchall():
        kept, back, why = [], [], []
        if _shut(pid):
            log.error("profile %s: the folder of its watch data can't be entered, so it stays as it is", pid)
            left, all_ = [*left, f"profile {pid}"], False
            continue

        def tidied():
            if not os.path.isdir(imports_dir(pid)):
                return

            def again():
                try:
                    return _merged_again(db, pid, why)
                except OSError as e:
                    if not _no_room(e):
                        raise
                    if _made_room(db, pid):   # (nothing is left for a second time)
                        return again()
                    if any(back) or not _marks(pid, STALE):
                        raise
                    log.error("profile %s: there's no room to merge its watch data again, so the next start does: %s", pid, type(e).__name__)
                    why.append(e)
                    return False
            if not drop_gone(db, pid, undoing=True, first=again, why=why) and mark and set(layers(db, pid)) & typed_imports(db, pid):
                again()   # (days typed in are marked by it)
            return not why
        # (what an undo set aside goes only once it's sure that nothing of it goes back)
        fine = _passing_over(pid, lambda: kept.append(_migrate_profile(db, pid)), why) and _passing_over(pid, lambda: back.append(_put_back(db, pid)), why)
        fine = fine and all([_passing_over(pid, lambda: _tidy_cycle(db, pid, why=why), why), _passing_over(pid, tidied, why)])   # (#223)
        _made_whole(db, pid)
        n, all_ = n + any(kept), all_ and fine
        room = [getattr(e, "errno", None) in cycle_tracking.NO_SPACE or getattr(e, "full", False) for e in why]
        owed = owed or any(room)
        left += [f"profile {pid}"] if not all(room) else []
    if mark and all_:
        dbm.meta_set(db, TYPED_MARKED, "1")
    if left or owed or repairs.was_tried(db, REPAIR):   # a file nobody can read is left, never owed: it doesn't keep an install from 0.5.0
        repairs.tried(db, REPAIR, left, owed)
    return n


def tidy_unsaved(db, pid):
    """After an import's save failed and rolled back: drop what it had written, and the merged file written again without it.
    Under the write lock, as forget_import's: an import or an undo under way holds it until its own rows are saved. Its summary
    is set aside first, under a name that's no import's (UNSAVED, which _put_back never takes for an undo's to give back),
    and removed last: a rebuild that failed is made at the next start (migrate), and the next import, which gets the same id,
    never has it."""
    with dbm.transaction(db):
        _tidy_cycle(db, pid, undoing=False)
        d, asides = imports_dir(pid), []
        for name in _gone(db, pid, _listed(d)):
            asides.append(os.path.join(d, f"{UNSAVED}{secrets.token_hex(4)}"))
            os.replace(os.path.join(d, name), asides[-1])
        if asides:
            rebuild(db, pid)
        for path in asides:
            _remove(path)


def _tidy_cycle(db, pid, undoing=True, why=None):
    """At start-up: drop the cycle records (#223) of imports that no longer exist, and of an undo stopped half-way (undoing:
    only when no undo can be running). While the profile's tracking setting can't be read, what an undo set aside of an import
    that's there stays. Returns False where one couldn't be removed; why: _clear's."""
    from . import cycle_tracking
    d = cycle_tracking.imported_dir(pid)
    names = _names(d)
    ids = [int(x[:-5]) for x in names if x.endswith(".json") and x[:-5].isdecimal()]
    asides = {x: int(m[2]) for x in names if (m := _ASIDE.fullmatch(x)) and m[2]}
    live = {r[0] for r in db.execute("SELECT id FROM imports WHERE profile_id=? AND id IN (SELECT value FROM json_each(?))",
                                     (pid, json.dumps(ids + list(asides.values()))))} if ids or asides else set()
    keep = {x for x, i in asides.items() if i in live} if asides and cycle_tracking.unreadable(db, pid) else set()
    gone = [x for x in names if (undoing or UNDOING not in x) and x not in keep
            and not (x.endswith(".json") and x[:-5].isdecimal() and int(x[:-5]) in live)]
    of_imports = {x for x in gone if x in asides or x.endswith(".json") and x[:-5].isdecimal()}
    if of_imports and not prof.tables_sound(db, "imports"):
        gone = [x for x in gone if x not in of_imports]
    done = True
    for x in gone:
        done = _clear(os.path.join(d, x), why) and done
    return done


def exists(db, pid):
    """Whether the profile has a watch summary for load to read (#477: one with nothing imported is shown as records),
    without reading it."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    return r is not None and (any(p and os.path.isfile(p) for p in (r["watch_file"], side_path(pid))) or config.PHONE and _own(db, pid))


def has(db, pid):
    """Whether the profile has watch or scale data, cheaply: its watch file or an import kept beside it is there (load
    reads them; #1103: a tab with nothing in it gives its place in a phone's bar)."""
    return exists(db, pid)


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
    if config.PHONE:   # (load may read the imports' own)
        out += tuple(sorted(_listed(imports_dir(pid))))
    return out


def load(db, pid, left=None):
    """What the Health tab reads: the profile's watch file with any import kept beside it merged in (the watch
    file winning, but over a day typed in on Sources, #822), or None when there is neither. A field that holds another
    kind of value than its readers take is left out (kinds.read, with left). On a phone what can't be read is left out too (lacks)."""
    r = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()
    if r is None:
        return None
    current, side = r["watch_file"], side_path(pid)
    if config.PHONE:
        return _load_on_phone(db, pid, current, side, left)
    base = kinds.read("watch", _shown(current), left)
    extra = None if current and _same(current, side) else kinds.read("watch", _shown(side), left)
    return merge(extra, base)


def _load_on_phone(db, pid, current, side, left):
    from . import phone_damage
    target, _ = _target(db, pid)
    best, _, all_ = _best(db, pid)

    def read(path):
        nonlocal all_
        if _same(path, target):
            return best
        got = _opened(path)
        all_ = all_ and (got is not None or not os.path.lexists(path))
        return got
    current = current or target
    base = kinds.read("watch", read(current), left)
    out = merge(None if _same(current, side) else kinds.read("watch", read(side), left), base)
    (_lacking.discard if all_ else _lacking.add)(pid)
    if not all_:
        phone_damage.meets(pid)
    return out
