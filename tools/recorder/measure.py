#!/usr/bin/env python3
"""How long the server takes, and how much memory, on a data folder with ten years of records (demo/generate.py --big):
to open it, read every record, back it up, check the backup, restore it, and at rest once it has started.

  python3 -I -B tools/recorder/measure.py --code ROOT [--runs 5] [--demo]

Each step runs in a process of its own, --runs times, and the median is kept. Prints JSON:
{"machine", "python", "runs", "events", "database_mb", "backup_mb", "steps": {step: {"seconds", "mb", "baseline_mb"}}}.
"seconds" is the step alone, the modules it needs imported; "baseline_mb" the resident memory the process holds as the
step begins, and "mb" its peak from then on, that included: the peak is reset just before (Linux's clear_refs), so what
importing took and gave back isn't counted. "at rest" is what the process holds once started, after that run's restore,
with no seconds and no baseline. --demo measures the demo instead, which is quick."""
import argparse, gc, json, os, platform, resource, shutil, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
STEPS = ("open", "read", "back up", "check", "restore", "at rest")
BACKUP = "sanguity-backup-20261115-120000.tar.gz"


def _memory(field):
    with open("/proc/self/status", encoding="ascii") as f:
        return next(int(line.split()[1]) / 1024 for line in f if line.startswith(field + ":"))


def _reset_peak():
    """The process's peak resident memory (VmHWM) counted from here; returns what it holds now."""
    with open("/proc/self/clear_refs", "w", encoding="ascii") as f:
        f.write("5")
    return _memory("VmRSS")


def _start():
    """The app started, up to where it would serve, no worker running."""
    import asyncio, contextlib, io
    from server import main
    main.background_workers = lambda: []

    async def start():
        async with main.lifespan(main.app):
            pass
    with contextlib.redirect_stdout(io.StringIO()):
        asyncio.run(start())


def _keys():
    """What a start loads before anything is read."""
    from server import atrest, crypto, db as dbm
    crypto.keyring.load()
    db = dbm.connect()
    atrest.load_pepper(db)
    return db


def _build(demo):
    """A new install with one profile holding the records."""
    sys.path.insert(0, os.path.join(HERE, "cases"))
    from server import accounts, config, demo as demos, profiles
    os.makedirs(os.path.dirname(config.KEY_FILE), exist_ok=True)
    _start()
    db = _keys()
    uid = accounts.create(db, "recorder", password="harbour lantern pebble crow")[0]
    if demo:
        pid = demos.add(db, uid)
    else:
        import types
        import big   # the recorder's case of ten years of records
        pid = profiles.create_profile(db, "Fictional", uid)
        big._load(types.SimpleNamespace(db=db, pid=pid))
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()


def _step(name):
    """One step, timed: what it says of itself."""
    from server import backup, config, records
    path = os.path.join(config.BACKUP_DIR, BACKUP)
    said = {}
    if name == "open":
        from server import main   # noqa: F401  (imported before the clock starts)
        work = _start
    elif name == "at rest":
        _start()
        gc.collect()
        return {"seconds": None, "mb": _memory("VmRSS"), "baseline_mb": None}
    else:
        db = _keys()
        if name == "read":
            def work():
                for (pid,) in db.execute("SELECT id FROM profiles").fetchall():
                    said["events"] = len(records.assemble(db, pid)["events"])
        elif name == "back up":
            def work():
                backup.create(name=BACKUP)
        elif name == "check":
            def work():
                backup.check(path)
        else:
            db.close()

            def work():
                backup.restore(path)
    baseline = _reset_peak()
    before = time.perf_counter()
    work()
    seconds = time.perf_counter() - before
    peak = max(_memory("VmHWM"), resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024)
    return {**said, "seconds": seconds, "mb": peak, "baseline_mb": baseline}


def _child(code, work, *args):
    at = lambda *parts: os.path.join(work, *parts)   # noqa: E731
    env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH") if k in os.environ}
    env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8", TZ="UTC", TMPDIR=at("tmp"), SANGUITY_DATA=at("data"),
               SANGUITY_RECORDS=at("records"), SANGUITY_BUILD=at("data", "build"), SANGUITY_BACKUPS=at("backups"),
               SANGUITY_WATCH_FILE=at("data", "watch", "daily.json"), SANGUITY_WATCH_STORE=at("data", "watch"),
               SANGUITY_WATCH_KEYS=at("watch-keys", "receiver-secrets.json"), SANGUITY_LEGACY_WWW=at("www"),
               SANGUITY_KEY_FILE=at("keys", "data_key"), SANGUITY_TESSERACT="off")
    done = subprocess.run([sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--code", code, "--child", *args],
                          env=env, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3600)
    if done.returncode:
        sys.stderr.write(done.stderr)
        raise SystemExit(f"{' '.join(args)} ended {done.returncode}")
    return json.loads(done.stdout.splitlines()[-1])


def measure(code, runs, demo):
    with tempfile.TemporaryDirectory(prefix="sanguity-measure-") as work:
        for name in ("tmp", "data", "records", "keys", "backups"):
            os.makedirs(os.path.join(work, name), exist_ok=True)
        _child(code, work, "build", *(["demo"] if demo else []))
        built = os.path.join(work, "built")
        shutil.copytree(os.path.join(work, "data"), built)
        database = os.path.getsize(os.path.join(built, "sanguity.db"))
        got = {name: [] for name in STEPS}
        for _ in range(runs):
            for name in STEPS:   # each on the folder as built; check and restore on this run's backup
                if name == "back up":
                    for old in os.listdir(os.path.join(work, "backups")):
                        os.remove(os.path.join(work, "backups", old))
                got[name].append(_child(code, work, "step", name))
            backup = os.path.getsize(os.path.join(work, "backups", BACKUP))
            shutil.rmtree(os.path.join(work, "data"))
            shutil.copytree(built, os.path.join(work, "data"))

        def middle(name, field):
            values = [one[field] for one in got[name]]
            return None if values[0] is None else round(statistics.median(values), 3)
        return {"machine": f"{platform.machine()}, {os.cpu_count()} CPUs", "python": platform.python_version(),
                "runs": runs, "events": got["read"][0]["events"], "database_mb": round(database / 1024 ** 2, 1),
                "backup_mb": round(backup / 1024 ** 2, 1),
                "steps": {name: {field: middle(name, field) for field in ("seconds", "mb", "baseline_mb")}
                          for name in STEPS}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Time and memory of the server on ten years of records.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--demo", action="store_true", help="the demo in place of the ten years")
    parser.add_argument("--child", nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    code = os.path.abspath(args.code)
    if args.child:
        sys.path[:0] = [code, HERE, os.path.dirname(HERE)]
        what = args.child[0]
        out = _build("demo" in args.child) if what == "build" else _step(args.child[1])
        print(json.dumps(out))
        return 0
    print(json.dumps(measure(code, args.runs, args.demo), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
