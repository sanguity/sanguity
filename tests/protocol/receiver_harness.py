#!/usr/bin/env python3
"""watch/receiver.py as the Life Dashboard Protocol's checker starts it (#1701). Tests only: never in the image, and the
receiver's own entry point runs unchanged. tests/protocol/README.md says which release of the checker is here, how the
receiver's tables are read as the checker's state, and what the receiver doesn't keep.

  receiver_harness.py --port PORT --db DIR   the receiver on PORT with DIR its data folder: a throwaway key file there,
                                             and $LIFE_DASHBOARD_SECRET sealed as one profile's secret
  receiver_harness.py --db DIR --dump        what the receiver kept in DIR, as JSON on stdout

With SANGUITY_TEST_SERVER=rust the receiver started is the Rust program's (tests/serving.py: SANGUITY_TEST_BINARY, its
command `receiver`), in the same environment and on the same folder; what it kept is read as before.
"""
import argparse, contextlib, importlib.util, json, os, runpy, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RECEIVER = os.path.join(ROOT, "watch", "receiver.py")
PROFILE, SLOT = 1, "1"   # a fresh install's first profile: a slot of its own, its id (#1101, #1103), not the retired ""
HAE = "health_auto_export"   # Health Auto Export's workouts share the exercise table; they aren't the protocol's
NO_SECRET = ("LIFE_DASHBOARD_SECRET isn't set: the Life Dashboard Protocol's checker sets it to each case's secret "
             "(tests/protocol/README.md)")


def paths(db):
    """The receiver's environment for a data folder, the key file inside it too (a throwaway)."""
    db = os.path.abspath(db)
    keys = os.path.join(db, "keys")
    return {"DATA": db, "KEYS_FILE": os.path.join(keys, "receiver-secrets.json"),
            "SECRET_FILE": os.path.join(keys, "no-shared-secret"),   # never made: no install-wide secret (#46)
            "SANGUITY_KEY_FILE": os.path.join(keys, "data_key")}


def keys_doc(secret):
    """The secrets file as server/watch_keys.publish writes it: one profile, its secret (none when empty), its owner
    having turned cycle tracking on (README: "What the checker is given")."""
    return {"version": 1, "legacy": False,
            "profiles": [{"profile": PROFILE, "slot": SLOT, "secret": secret}] if secret else [],
            "cycle": [SLOT], "cycle_purge": {}, "deleted": {}, "slots": [SLOT]}


def serve(db, port):
    secret = os.environ.get("LIFE_DASHBOARD_SECRET")
    if secret is None:
        sys.exit(NO_SECRET)
    sys.path.insert(0, ROOT)
    from tests import serving
    try:
        program = serving.binary() if serving.chosen() == "rust" else None
    except serving.NotServed as e:
        sys.exit(str(e))
    os.environ.update(paths(db), PORT=str(int(port)))
    from server import crypto   # (after SANGUITY_KEY_FILE is set: server.config reads it at import)
    crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"])   # kept when the checker starts it again on this folder
    crypto.keyring.load()
    crypto.write_file(os.environ["KEYS_FILE"], json.dumps(keys_doc(secret), separators=(",", ":")).encode())
    if program:
        os.execv(program, [program, "receiver"])
    sys.argv = [RECEIVER]
    runpy.run_path(RECEIVER, run_name="__main__")   # the receiver's own start, as Docker runs it


def load_receiver():
    spec = importlib.util.spec_from_file_location("watch_receiver", RECEIVER)
    rx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rx)
    return rx


def _t(sec):
    return datetime.fromtimestamp(sec, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _put(out, typ, key, fields):
    out.setdefault(typ, {})[key] = {k: v for k, v in fields.items() if v is not None and v != ""}


def state(rx, store):
    """What a slot's database holds of the protocol's records, days and buckets, by the protocol's names and in its
    shape (README). Only what's kept: a field the receiver doesn't keep isn't made up. hrv: how the receiver reads each
    heart rate variability record and bucket, by its method (R28). Every type it keeps is printed, {} when it holds
    none of it: the checker compares the types and fields printed (README)."""
    db, hrv = store.db, {}
    records = {t: {} for t in (*rx.SAMPLE_TYPES, "sleep", "exercise", "blood_glucose", *rx.cycle.HC)}
    days = {"daily_totals": {}}
    buckets = {t: {} for t in (*rx.SAMPLE_TYPES, "steps", "distance", "active_calories", "total_calories")}
    for typ, uuid, t, v, v2, src, app, method in db.execute(
            "SELECT type, uuid, t, v, v2, src, app, method FROM samples ORDER BY type, uuid"):
        if typ in rx.SAMPLE_TYPES and not uuid.startswith(typ + "@"):   # (one sent without a uuid: not the protocol's)
            f1, f2 = rx.SAMPLE_TYPES[typ]
            _put(records, typ, uuid, {"uuid": uuid, "time": _t(t), f1: v, **({f2: v2} if f2 else {}), "source": src})
            if typ == "heart_rate_variability":
                hrv[uuid] = method or ("sdnn" if app == rx.IOS else "rmssd")   # (none: kept before #1701, by its phone)
    for uuid, end, dur, stages, src in db.execute("SELECT uuid, end_t, duration, stages, src FROM sleep ORDER BY uuid"):
        if not uuid.startswith("sleep@"):
            _put(records, "sleep", uuid, {"uuid": uuid, "session_end_time": _t(end), "duration_seconds": dur,
                                          "stages": json.loads(stages or "[]"), "source": src})
    for uuid, s, e, typ, name, title, dur, src in db.execute(
            "SELECT uuid, start_t, end_t, type, name, title, duration, src FROM exercise WHERE src IS NOT ? ORDER BY uuid",
            (HAE,)):
        if not uuid.startswith("ex@"):
            _put(records, "exercise", uuid, {"uuid": uuid, "start_time": _t(s), "end_time": _t(e), "type": typ, "name": name,
                                             "title": title, "duration_seconds": dur, "source": src})
    # (#1966) any Life Dashboard Protocol sender's, kept as its own: every one but Health Auto Export's
    for rid, t, v, src in db.execute("SELECT id, t, v, src FROM glucose WHERE app != 'hae' ORDER BY id, app"):
        if not rid.startswith("glucose@"):   # kept in mg/dL
            _put(records, "blood_glucose", rid, {"uuid": rid, "time": _t(t), "milligrams_per_deciliter": v, "source": src})
    key = {kind: k for k, kind in rx.cycle.HC.items()}
    for kind, rid, src in db.execute("SELECT kind, id, src FROM cycle WHERE app != 'hae' ORDER BY kind, id, app"):
        if not rid.startswith(f"{kind}@"):   # kept: a local day and a word, not the protocol's fields as sent (README)
            _put(records, key[kind], rid, {"uuid": rid, "source": src})
    for day, (steps, dist, act, tot) in sorted(store.day_totals().items()):   # (#1944) per sender: the day's, as the summary's
        _put(days, "daily_totals", day, {"date": day, "steps": steps, "distance_meters": dist, "active_calories": act,
                                         "total_calories": tot})
    method_of = {typ: method for method, typ in rx.HRV_BUCKET.items()}   # HRV buckets: a type for each method (R28)
    for typ, s, e, n, avg, mn, mx, tot in db.execute(
            "SELECT type, start, end_, n, avg, min, max, total FROM buckets ORDER BY type IN (?, ?), type, start",
            (rx.SDNN, rx.HRV_UNKNOWN)):
        method = method_of.get(typ)   # SDNN's and unknown's kept apart: the protocol's type, and listed last, so they win a start
        _put(buckets, "heart_rate_variability" if method else typ, _t(s),
             {"bucket_start": _t(s), "bucket_end": _t(e), "sample_count": n, "avg": avg, "min": mn, "max": mx, "total": tot})
        if method:
            hrv[_t(s)] = method
    return {"records": records, "days": days, "buckets": buckets, "hrv": hrv}


def dump(db):
    os.environ.update(paths(db))
    with contextlib.redirect_stdout(sys.stderr):   # the receiver's log lines aren't the state
        rx = load_receiver()
        rx.load_key()
        store = rx.Store(SLOT)
        store.catch_up()   # its snapshot, then every upload archived since: as the receiver reads them at its start
    print(json.dumps(state(rx, store), sort_keys=True))


def main(argv):
    a = argparse.ArgumentParser(description="watch/receiver.py as the Life Dashboard Protocol's checker starts it")
    a.add_argument("--db", required=True)
    a.add_argument("--port", type=int)
    a.add_argument("--dump", action="store_true")
    o = a.parse_args(argv)
    if o.dump:
        return dump(o.db)
    if o.port is None:
        a.error("--port is needed to serve (or --dump to print what's kept)")
    serve(o.db, o.port)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
