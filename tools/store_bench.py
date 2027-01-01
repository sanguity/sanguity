#!/usr/bin/env python3
"""The Rust data store beside the Python server on ten years of made-up records (demo/generate.py --big): time, and
memory at rest and at each step's peak. Not part of CI.

  python3 -I -B tools/store_bench.py [--runs 5] [--work DIR]

Run it with a Python that has the server's requirements, on the machine the numbers are for. It builds the folder as
tools/recorder/measure.py does and the Rust side in release (crates/store/examples/big.rs), then runs each step on one
side and then on the other, each run in a process of its own, and prints the tables. The load is read before and after
each side of a pair; a pair over which it changed is run again.

Seconds are the step alone; memory is the process's resident memory, its peak reset with Linux's clear_refs as the
step begins. Of each the lowest, median and highest run are printed. Memory is shown as what the process held before
the step, its peak, and the growth between the two; only the growths are set against each other, since what 0.4.2
holds before a step is Python and the server's modules and what the Rust holds is the store alone. Where 0.4.2 grew by
less than 1 MB there is no ratio, only the difference. "at rest" is the
whole process once started: the store alone against the whole 0.4.2 server, which says nothing yet of an app's.

Where the records to be saved are held before the clock starts: the Rust's save and 0.4.2's insert of the same rows.
0.4.2's import_dataset reads the generated dataset and its files inside the clock, so the insert is the row to hold
the Rust's save against.

0.4.2's side of open, read, back up, check and restore over today's data is measure.py's own step. Three rows are added
here: its read of the same rows and sealed values and nothing more, its insert of the same rows in one transaction, and
a restore into a folder without a database."""
import argparse, contextlib, io, json, os, platform, shutil, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(HERE, "recorder"))
import measure   # noqa: E402

# what the import brought, and what people wrote themselves
IMPORTED = ("imports", "series", "events", "results", "documents")
OWN = ("journal", "med_entries", "med_doses", "med_supply", "family_entries", "followups", "cost_plans", "cost_bills",
       "claim_appeals", "visit_preps", "doc_links", "doc_rules", "med_reminders", "insurance_plans", "records_requests",
       "doc_catalog", "doc_tags", "visit_prep_items")
# (row, 0.4.2's step, the Rust's step); None: the table takes it from another row
ROWS = (("open to first answer (the store alone, against the whole server's start)", "open", "open"),
        ("read every record and open its seals (0.4.2: records.assemble, which also builds the full view of the records; "
         "Rust doesn't yet)", "read", "read"),
        ("read: the same rows opened and nothing more (the like-for-like row)", "rows", "read"),
        ("save an import of that size (0.4.2: import_dataset, which also reads the dataset inside the clock)", "import",
         "save"),
        ("save: the same rows inserted and nothing more (the like-for-like row)", "insert", "save"),
        ("back up (gzip level 6 against 9; at level 9 the Rust took 0.49 s, 1.5x, measured once in review)", "back up",
         "backup"),
        ("check", "check", "check"),
        ("restore into a folder without a database (not settled: 0.24 to 2.5 s with the disk)", "restore empty",
         "restore"),
        ("restore over today's data", "restore", "restore over"),
        ("at rest", "at rest", "rest"))
REPEATS = 3


# ---------------------------------------------------------------- 0.4.2's added steps, in a process of their own

def _timed(work, **said):
    baseline = measure._reset_peak()
    before = time.perf_counter()
    count = work()
    return {"seconds": time.perf_counter() - before, "mb": measure._memory("VmHWM"), "baseline_mb": baseline,
            "count": count, **said}


def _opened(db, table, where="", args=()):
    """A table's rows, each sealed value opened and read."""
    from server import crypto
    for row in db.execute(f"SELECT * FROM {table} {where}", args):
        out = dict(row)
        for name, value in out.items():
            if isinstance(value, str) and value.startswith("enc:1:"):
                text = crypto.dec(value)
                out[name] = (True, json.loads(text) if text[:1] in "{[" else text)
        yield out


def _added(name, source):
    """A step measure.py doesn't have; source: the folder an import is read from."""
    from server import crypto, profiles
    if name == "restore-empty":   # (measure.py's restore opens today's database first, and there is none)
        from server import backup, config, records   # noqa: F401  (imported before the clock starts)
        crypto.keyring.load()
        return _timed(lambda: backup.restore(os.path.join(config.BACKUP_DIR, measure.BACKUP)) and None)
    if name == "rows":
        db = measure._keys()
        return _timed(lambda: sum(isinstance(v, tuple) for table in IMPORTED + OWN for row in _opened(db, table)
                                  for v in row.values()))
    if name == "insert":
        import sqlite3
        from server import accounts, db as dbm
        measure._start()
        db = measure._keys()
        uid = accounts.create(db, "recorder", password="harbour lantern pebble crow")[0]
        profiles.create_profile(db, "Fictional", uid)
        old = sqlite3.connect(f"file:{os.path.join(source, 'sanguity.db')}?mode=ro", uri=True)
        old.row_factory = sqlite3.Row
        rows = {table: list(_opened(old, table)) for table in IMPORTED}
        old.close()

        def work():
            with dbm.transaction(db):
                for table in IMPORTED:
                    for row in rows[table]:
                        values = [crypto.enc(v[1] if isinstance(v[1], str) else
                                             json.dumps(v[1], separators=(",", ":"), ensure_ascii=False))
                                  if isinstance(v, tuple) else v for v in row.values()]
                        db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", values)
            return sum(map(len, rows.values()))
        return _timed(work)
    raise SystemExit(f"no step {name}")


def _import():
    """0.4.2's own save of an import: the generated ten years, sealed as its folder keeps them, then import_dataset
    alone (what tools/recorder/cases/big.py does)."""
    from server import accounts, crypto, demo, profiles
    measure._start()
    db = measure._keys()
    uid = accounts.create(db, "recorder", password="harbour lantern pebble crow")[0]
    pid = profiles.create_profile(db, "Fictional", uid)
    base = profiles.imported_dir(pid)
    os.makedirs(base, mode=0o700, exist_ok=True)
    new = os.path.join(base, profiles.UNPACKING + "big")
    made = subprocess.run([sys.executable, "-I", demo.GENERATOR, new, "--end", "2026-11-15", "--big", "--watch",
                           os.path.join(new, "watch")], capture_output=True, text=True, timeout=600)
    if made.returncode:
        raise SystemExit("the generator failed: " + made.stderr)
    for folder, _, names in sorted(os.walk(new)):
        for name in sorted(names):
            with open(os.path.join(folder, name), "rb") as f:
                body = f.read()
            if crypto.needs_resealing(body[:8]):
                crypto.write_file(os.path.join(folder, name), body)

    def work():
        with contextlib.redirect_stdout(io.StringIO()):
            return profiles.import_dataset(db, pid, new, unpacked=True)
    return _timed(work)


# ---------------------------------------------------------------- running both

def _env(work, data):
    at = lambda *parts: os.path.join(work, *parts)   # noqa: E731
    env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH") if k in os.environ}
    env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8", TZ="UTC", TMPDIR=at("tmp"), SANGUITY_DATA=data,
               SANGUITY_RECORDS=at("records"), SANGUITY_BUILD=os.path.join(data, "build"),
               SANGUITY_BACKUPS=at("backups"), SANGUITY_WATCH_FILE=os.path.join(data, "watch", "daily.json"),
               SANGUITY_WATCH_STORE=os.path.join(data, "watch"),
               SANGUITY_WATCH_KEYS=at("watch-keys", "receiver-secrets.json"), SANGUITY_LEGACY_WWW=at("www"),
               SANGUITY_KEY_FILE=at("keys", "data_key"), SANGUITY_TESSERACT="off")
    return env


def _last(args, env, cwd):
    done = subprocess.run(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=3600)
    if done.returncode:
        sys.stderr.write(done.stderr[-4000:])
        raise SystemExit(f"{' '.join(args[-3:])} ended {done.returncode}")
    return json.loads(done.stdout.splitlines()[-1])


class Bench:
    def __init__(self, work, rust):
        self.work, self.rust = work, rust
        for name in ("tmp", "data", "records", "keys", "backups", "rs-backups"):
            os.makedirs(self.at(name), exist_ok=True)
        measure._child(ROOT, work, "build")
        shutil.copytree(self.at("data"), self.at("built"))

    def at(self, *parts):
        return os.path.join(self.work, *parts)

    def fresh(self, *names):
        for name in names:
            shutil.rmtree(self.at(name), ignore_errors=True)
            os.makedirs(self.at(name))

    def built(self):
        """The data folder as it was built, where its documents' paths say it is."""
        shutil.rmtree(self.at("data"), ignore_errors=True)
        shutil.copytree(self.at("built"), self.at("data"))

    def python(self, step):
        env = _env(self.work, self.at("data"))
        me = [sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--child", step, "--source", self.at("built")]
        if step in ("rows", "insert", "import"):
            if step != "rows":
                self.fresh("new", "keys-new")
                env = _env(self.work, self.at("new"))
                if step == "import":
                    env["SANGUITY_KEY_FILE"] = self.at("keys-new", "data_key")
            return _last(me, env, self.work)
        if step == "back up":
            self.fresh("backups")
        if step == "restore empty":
            self.fresh("data")
            out = _last(me[:-3] + ["restore-empty"] + me[-2:], env, self.work)
        else:
            out = measure._child(ROOT, self.work, "step", step)
        if step.startswith("restore"):
            self.built()
        return out

    def rust_step(self, step):
        env = _env(self.work, self.at("data"))
        archive = self.at("rs-backups")
        # "restore over" is the restore over the folder as it is built, with its database; "restore" into an empty one
        over, step = step == "restore over", step.split()[0]
        args = [self.rust, step, self.at("data")]
        if step == "save":
            self.fresh("new")
            args.append(self.at("new"))
        elif step == "backup":
            self.fresh("rs-backups")
            args.append(archive)
        elif step in ("check", "restore"):
            args.append(os.path.join(archive, sorted(os.listdir(archive))[-1]))
        if step == "restore" and not over:
            self.fresh("data")
        out = _last(args, env, self.work)
        if over and not any(name.startswith("before-restore-") for name in os.listdir(self.at("data"))):
            raise SystemExit("the restore moved nothing aside: it did not run over today's data")
        if step == "restore":
            self.built()
        return out


def run(bench, runs):
    got = {row: ([], []) for row, _, _ in ROWS}
    loads = []
    for number in range(runs):
        bench.built()
        for row, py, rs in ROWS:
            for attempt in range(REPEATS):
                load = [os.getloadavg()[0]]
                python = bench.python(py)
                load.append(os.getloadavg()[0])
                rust = bench.rust_step(rs) if rs else None
                load.append(os.getloadavg()[0])
                changed = max(load) - min(load) > max(1.0, 0.25 * max(load))
                print(f"run {number + 1} {row}: load " + " then ".join(f"{one:.1f}" for one in load)
                      + (", again" if changed and attempt + 1 < REPEATS else ", kept all the same" if changed else ""),
                      file=sys.stderr, flush=True)
                if not changed:
                    break
            loads += load
            got[row][0].append(python)
            if rust:
                got[row][1].append(rust)
    return got, loads


def _spread(values, form):
    """Lowest, median and highest."""
    if not values:
        return "-"
    return " / ".join(format(f(values), form) for f in (min, statistics.median, max))


def _growth(one):
    return one["mb"] - one["baseline_mb"]


def table(got):
    def ratio(py, rs):
        return "-" if not (py and rs and statistics.median(py) > 0) else \
            format(statistics.median(rs) / statistics.median(py), ".2f")

    def of_growth(py, rs):
        """No ratio over next to nothing: the difference instead."""
        if py and rs and statistics.median(py) < 1:
            return f"- ({statistics.median(rs) - statistics.median(py):+.1f} MB)"
        return ratio(py, rs)
    print("Each cell: lowest / median / highest. Ratios are Rust over 0.4.2, of the medians.")
    print()
    print("| step | 0.4.2 s | Rust s | ratio |")
    print("|---|---|---|---|")
    for row, _, _ in ROWS:
        py, rs = ([one["seconds"] for one in side if one["seconds"] is not None] for side in got[row])
        if py or rs:
            print(f"| {row} | {_spread(py, '.3f')} | {_spread(rs, '.3f')} | {ratio(py, rs)} |")
    print()
    print("| step, MB | 0.4.2 before | 0.4.2 peak | 0.4.2 growth | Rust before | Rust peak | Rust growth "
          "| ratio of growth |")
    print("|---|---|---|---|---|---|---|---|")
    for row, _, _ in ROWS:
        sides = [[one for one in side if one["baseline_mb"] is not None] for side in got[row]]
        if not any(sides):
            continue
        cells = [row]
        for side in sides:
            cells += [_spread([one["baseline_mb"] for one in side], ".1f"), _spread([one["mb"] for one in side], ".1f"),
                      _spread([_growth(one) for one in side], ".1f")]
        cells.append(of_growth(*([_growth(one) for one in side] for side in sides)))
        print("| " + " | ".join(cells) + " |")
    py, rs = ([one["mb"] for one in side] for side in got["at rest"])
    print()
    print(f"At rest, the whole process: the store alone against the whole 0.4.2 server: {_spread(rs, '.1f')} MB "
          f"against {_spread(py, '.1f')} MB. The app's own figure comes with the Rust server.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="The Rust data store beside the Python server on ten years of records.")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--work", help="an empty folder to work in, kept; else one of the system's, removed")
    parser.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("--source", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        sys.path[:0] = [ROOT]
        print(json.dumps(_import() if args.child == "import" else _added(args.child, args.source)))
        return 0
    if args.work and os.path.isdir(args.work) and os.listdir(args.work):
        parser.error("--work is not empty: folders in it are removed and made again")
    crates = os.path.join(ROOT, "crates")
    subprocess.run(["cargo", "build", "--locked", "--release", "-p", "store", "--example", "big"], cwd=crates,
                   check=True)
    target = os.environ.get("CARGO_TARGET_DIR") or os.path.join(crates, "target")
    rust = os.path.join(os.path.abspath(target), "release", "examples", "big")
    with contextlib.ExitStack() as held:
        work = args.work and os.path.abspath(args.work)
        if not work:
            work = held.enter_context(tempfile.TemporaryDirectory(prefix="sanguity-bench-"))
        bench = Bench(work, rust)
        got, loads = run(bench, args.runs)
        database = os.path.getsize(bench.at("built", "sanguity.db")) / 1024 ** 2
        backups = [os.path.getsize(os.path.join(bench.at(folder), name)) / 1024 ** 2
                   for folder in ("backups", "rs-backups") for name in os.listdir(bench.at(folder))]
    print(f"{platform.machine()}, {os.cpu_count()} CPUs, Python {platform.python_version()}, {args.runs} runs, medians; "
          f"load around the runs {min(loads):.1f} to {max(loads):.1f}")
    print(f"database {database:.1f} MB; backups " + ", ".join(f"{size:.1f} MB" for size in backups))
    table(got)
    print("counts: " + json.dumps({row: [v[0].get("count", v[0].get("events")) if v else None for v in sides]
                                   for row, sides in got.items()}))
    print("parts of the Rust's steps, seconds: " + json.dumps(
        {row: {name: round(statistics.median(one["parts"][name] for one in rs), 4) for name in rs[0]["parts"]}
         for row, (_, rs) in got.items() if rs and rs[0]["parts"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
