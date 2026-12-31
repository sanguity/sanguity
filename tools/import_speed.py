#!/usr/bin/env python3
"""The Rust reader of lab spreadsheets measured against the server's own, on one machine, each side in turn.

  python3 -I -B tools/import_speed.py --code ROOT --rust EXE --out DIR [--runs N] [--sizes NAME,...] [--largest FILE]
      [--data-kb N] [--answer-mb N] [--label TEXT] [--fixtures DIR]

For each file (SIZES) and each side, after one run that isn't measured, --runs runs of:
- the read alone, in a process already started: csv_labs.parse, and the crate's parse;
- the whole job, from starting the child to its answer in hand: the server's child process (sandbox.run of
  importers.read), and EXE (crates/records/examples/import, release build) run once for each file.
Memory is the highest resident size (VmHWM) of the whole job's child. EXE runs under the server child's own limit of
address space. An answer that differs from 0.4.2's is not measured: nothing is written and the tool fails.

A file 0.4.2 can't read inside its limits is lowered to the largest it can. "largest-narrow" and "largest-wide" are the
largest it reads at all, searched for as tools/recorder/importer.py --largest does, or taken from that run's made.json
(--largest). Writes DIR/table.md and DIR/speed.json and prints the table. Exit 0: every file measured on both sides and
every answer the same; 1: not; 2: nothing was measured."""
import argparse, datetime, hashlib, json, os, platform, resource, shutil, statistics, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (os.path.join(HERE, "recorder"),) if p not in sys.path]
import canon, importer   # noqa: E402

FIXTURES = os.path.normpath(os.path.join(HERE, os.pardir, "tests", "fixtures"))
# the plan's files: the smallest (start-up cost), about ten years of a person's results, a big import, and 0.4.2's own
# limit for two layouts
SIZES = ("us_comma", "5000", "200000", "largest-narrow", "largest-wide")
ROWS = {"5000": 5000, "200000": 200000}   # of the labs layout
MB = 1024 * 1024
UPLOAD = "upload.csv"
ALONE_MEMORY = 4096 * MB   # the process that reads again and again also writes the answer's digest, so it isn't measured
ALONE_SECONDS = 3600


class Failed(Exception):
    """Something that wasn't measured, or an answer that differs"""


def labs_row(i):
    day = datetime.date(2015, 1, 1) + datetime.timedelta(days=(i // 20) % 3650)
    return f"{day.isoformat()},Analyte number {i % 40},{i % 1000}.{i % 7},mg/dL,10 - 20,\n"


importer.LAYOUTS["labs"] = ("Date,Test,Value,Unit,Reference range,Flag\n", labs_row)


# ---------------------------------------------------------------- the server's side

# The read alone, in the child (sandbox.PRELOAD imports it there)
_ALONE = '''
import hashlib, json, os, sys, time


def digest(data):
    out = hashlib.sha256()
    for piece in json.JSONEncoder(separators=(",", ":")).iterencode(data):
        out.update(piece.encode("ascii"))
    return out.hexdigest()


def alone(send, files, runs, recorder):
    sys.path.insert(0, recorder)
    import canon
    from server import importers
    from server.importers import common, csv_labs
    times, first = [], None
    for _ in range(runs + 1):
        out = None
        with common.reading_heard() as reading:
            start = time.perf_counter()
            out = csv_labs.parse(files)
            times.append(time.perf_counter() - start)
        said = (digest(out["data"]), canon.dumps({**{k: v for k, v in out.items() if k != "data"},
                                                  "took": sorted(reading.read), "problem": bool(importers.check(out))}))
        first = first or said
        if said != first:
            raise ValueError("two reads of one file gave two answers")
    return {"times": times[1:], "data": first[0], "rest": first[1]}
'''

# Where sandbox's child writes what it sends: its peak is read there, after the answer is pickled
_SENDS = "    view = memoryview(head.pack(len(raw)) + raw)\n"


def data_digest(data):
    out = hashlib.sha256()
    for piece in json.JSONEncoder(separators=(",", ":")).iterencode(data):
        out.update(piece.encode("ascii"))
    return out.hexdigest()


class Server:
    """0.4.2's own reader, in the server's child process, with the child's peak memory written to a file."""

    def __init__(self, work):
        from server import sandbox
        self.sandbox = sandbox
        self.peak = os.path.join(work, "peak")
        with open(os.path.join(work, "import_speed_child.py"), "w", encoding="ascii") as f:
            f.write(_ALONE)
        sandbox.PRELOAD.append((work, "import_speed_child"))
        if sandbox._CHILD.count(_SENDS) != 1:
            raise Failed("sandbox's child isn't the one this tool measures")
        sandbox._CHILD = sandbox._CHILD.replace(_SENDS, _SENDS + (
            "    with open('/proc/self/status') as status, "
            f"open({self.peak!r}, 'w') as peak:\n"
            "        peak.write(next(line.split()[1] for line in status if line.startswith('VmHWM:')))\n"))

    def alone(self, path, runs):
        return self.sandbox.run("import_speed_child:alone", {UPLOAD: path}, runs, os.path.join(HERE, "recorder"),
                                memory=ALONE_MEMORY, seconds=ALONE_SECONDS)

    def job(self, path):
        """(seconds, peak KB, importers.read's answer)"""
        if os.path.exists(self.peak):
            os.remove(self.peak)
        start = time.perf_counter()
        out = self.sandbox.run("server.importers:read", "csv", {UPLOAD: path}, False)
        took = time.perf_counter() - start
        with open(self.peak, encoding="ascii") as f:
            return took, int(f.read()), out


# ---------------------------------------------------------------- the Rust side

def rust_run(exe, folder, runs, limits):
    """(seconds, the answer's bytes, {"reads": [seconds], "peak_kb"})"""
    def limited():
        resource.setrlimit(resource.RLIMIT_AS, (limits["address"],) * 2)
        if limits["data"]:
            resource.setrlimit(resource.RLIMIT_DATA, (limits["data"],) * 2)

    start = time.perf_counter()
    try:
        done = subprocess.run([exe, "--runs", str(runs), folder], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              preexec_fn=limited, timeout=ALONE_SECONDS)
    except (OSError, subprocess.SubprocessError) as e:
        raise Failed(f"the Rust reader didn't run: {type(e).__name__}") from None
    took = time.perf_counter() - start
    if done.returncode:
        raise Failed(f"the Rust reader ended with {done.returncode}: {done.stderr.decode(errors='replace')[-300:]}")
    try:
        said = json.loads(done.stderr.splitlines()[-1])
        if len(said["reads"]) != runs + 1:
            raise ValueError
    except (IndexError, KeyError, TypeError, ValueError):
        raise Failed("the Rust reader didn't say what it measured") from None
    return took, done.stdout, said


def same_as_server(answer, alone):
    """Raises unless the Rust's written answer is what 0.4.2's read gave."""
    try:
        value = json.loads(answer)
    except ValueError:
        raise Failed("the Rust reader's answer can't be read") from None
    if "~refused" in value:
        raise Failed(f"the Rust reader refused a file 0.4.2 reads: {value['~refused']}")
    if "data" not in value or data_digest(value.pop("data")) != alone["data"]:
        raise Failed("the Rust reader's data differs from 0.4.2's")
    # as written, so that 1, 1.0 and true differ
    if json.dumps(value, sort_keys=True) != json.dumps(json.loads(alone["rest"]), sort_keys=True):
        raise Failed("the Rust reader's warnings, questions or files read differ from 0.4.2's")


# ---------------------------------------------------------------- one file

def spread(times):
    return {"median": statistics.median(times), "worst": max(times)}


def measure(server, exe, path, folder, runs, limits):
    """Both sides' figures for one file, every answer compared."""
    alone = server.alone(path, runs)
    os.makedirs(folder)
    shutil.copyfile(path, os.path.join(folder, UPLOAD))
    with open(os.path.join(folder, "request.json"), "w", encoding="ascii") as f:
        f.write(canon.dumps({"importer": "csv", "files": [UPLOAD], "call": "parse", "mapping": None,
                             "header_rows": None, "dates": None, "prefer": None, "saved": None, "reported": None,
                             "edition": "server"}))
    _, answer, said = rust_run(exe, folder, runs, limits)
    same_as_server(answer, alone)
    checked, reads = hashlib.sha256(answer).digest(), said["reads"][1:]

    # a job of each side in turn, so that a slow spell of the machine falls on both
    took_python, peak_python, took_rust, peak_rust = [], [], [], []
    for n in range(runs + 1):
        took, peak, out = server.job(path)
        if out["problems"] or data_digest(out["data"]) != alone["data"]:
            raise Failed("0.4.2's job and its read alone gave two answers")
        del out
        if n:
            took_python.append(took)
            peak_python.append(peak)
        took, answer, said = rust_run(exe, folder, 0, limits)
        if hashlib.sha256(answer).digest() != checked:
            raise Failed("the Rust reader gave two answers")
        if n:
            took_rust.append(took)
            peak_rust.append(said["peak_kb"])
    return {"python": {"read": spread(alone["times"]), "job": spread(took_python), "peak_kb": max(peak_python)},
            "rust": {"read": spread(reads), "job": spread(took_rust), "peak_kb": max(peak_rust)}}


def rows_of(path):
    with open(path, "rb") as f:
        return sum(piece.count(b"\n") for piece in iter(lambda: f.read(MB), b"")) - 1


def server_limits(answer_mb):
    from server import sandbox
    from server.importers import csv_labs
    return {"memory_bytes": sandbox.MEMORY, "seconds": sandbox.SECONDS,
            "answer_bytes": answer_mb * MB if answer_mb else sandbox.MAX_RESULT, "file_bytes": csv_labs.MAX_BYTES}


def file_of(name, work, fixtures, limits, known):
    """The file for a size, at work/NAME.csv, and what is said of it: how it was lowered."""
    path = os.path.join(work, f"{name}.csv")
    if name == "us_comma":
        shutil.copyfile(os.path.join(fixtures, "csv", "us_comma.csv"), path)
        return path, ""
    if name.startswith("largest-"):
        layout = name.removeprefix("largest-")
        found = known[layout] if known else importer.largest(layout, limits, work)
        if not found["rows"]:
            raise Failed(f"0.4.2 read no file of the {layout} layout")
        importer.write_rows(path, layout, found["rows"])
        return path, ""
    rows = ROWS[name]
    importer.write_rows(path, "labs", rows)
    why, _, _ = importer.probe(path, limits)
    if why is None:
        return path, ""
    found = importer.largest("labs", {**limits, "file_bytes": os.path.getsize(path)}, work)
    if not found["rows"]:
        raise Failed(f"0.4.2 read no file of the layout of {rows:,} rows")
    importer.write_rows(path, "labs", found["rows"])
    return path, f"lowered from {rows:,} rows: 0.4.2 stops by {why}"


# ---------------------------------------------------------------- the table

def seconds(value):
    return f"{value * 1000:.1f} ms" if value < 1 else f"{value:.2f} s"


def table(results, label, runs):
    lines = [f"Lab spreadsheet import: 0.4.2 and Rust ({label})", "",
             f"{platform.machine()}, {os.cpu_count()} CPUs; {runs} runs after one unmeasured; median and worst. "
             "Peak memory is the whole job's child (VmHWM), the highest of the runs.", "",
             "| File | Lines | Size | Side | Read alone | Whole job | Peak memory |",
             "|---|---|---|---|---|---|---|"]
    for r in results:
        name = r["name"] + (f" ({r['note']})" if r["note"] else "")
        for side, said in (("0.4.2", r["python"]), ("Rust", r["rust"])):
            lines.append(f"| {name} | {r['rows']:,} | {r['bytes'] / 1e6:.2f} MB | {side} | "
                         f"{seconds(said['read']['median'])} / {seconds(said['read']['worst'])} | "
                         f"{seconds(said['job']['median'])} / {seconds(said['job']['worst'])} | "
                         f"{said['peak_kb'] / 1024:.0f} MB |")
        ratio = [r["rust"][k]["median"] / r["python"][k]["median"] for k in ("read", "job")]
        lines.append(f"| {name} | | | Rust / 0.4.2 | {ratio[0]:.2f} | {ratio[1]:.2f} | "
                     f"{r['rust']['peak_kb'] / r['python']['peak_kb']:.2f} |")
    return "\n".join(lines) + "\n"


def incomplete(results, sizes):
    """The sizes without figures of both sides"""
    done = {r["name"] for r in results if all(k in r.get(side, {}) for side in ("python", "rust")
                                              for k in ("read", "job", "peak_kb"))}
    return [name for name in sizes if name not in done]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0], allow_abbrev=False)
    p.add_argument("--code", required=True, help="the checkout the server is imported from")
    p.add_argument("--rust", required=True, help="the release build of crates/records/examples/import")
    p.add_argument("--out", required=True, help="a folder for table.md and speed.json")
    p.add_argument("--runs", type=int, default=10)
    p.add_argument("--sizes", default=",".join(SIZES), help="only these files")
    p.add_argument("--largest", help="made.json of importer.py --largest, in place of searching")
    p.add_argument("--data-kb", type=int, help="a data limit on the Rust reader, beside the address space's")
    p.add_argument("--answer-mb", type=int, help="a smaller limit on 0.4.2's answer (the tests')")
    p.add_argument("--label", default="this checkout, not the published image")
    p.add_argument("--fixtures", default=FIXTURES)
    a = p.parse_args(argv)
    sizes = a.sizes.split(",")
    if a.runs < 1 or not set(sizes) <= set(SIZES):
        print(f"Not measuring: --runs is at least 1 and --sizes are of {', '.join(SIZES)}.", file=sys.stderr)
        return 2
    exe = os.path.abspath(a.rust)
    if not os.access(exe, os.X_OK):
        print(f"Not measuring: {exe} isn't a program.", file=sys.stderr)
        return 2
    known = None
    if a.largest:
        with open(a.largest, encoding="ascii") as f:
            known = json.load(f)["largest"]
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    importer.setup(a.code)
    from server import sandbox
    limits = server_limits(a.answer_mb)
    results, failed = [], False
    with tempfile.TemporaryDirectory(prefix="import-speed-") as work:
        was = sandbox._CHILD, list(sandbox.PRELOAD), sandbox.MAX_RESULT
        try:
            server = Server(work)
            sandbox.MAX_RESULT = limits["answer_bytes"]
            for name in sizes:
                try:
                    path, note = file_of(name, work, a.fixtures, limits, known)
                    found = measure(server, exe, path, os.path.join(work, name), a.runs,
                                    {"address": limits["memory_bytes"], "data": a.data_kb and a.data_kb * 1024})
                    results.append({"name": name, "rows": rows_of(path), "bytes": os.path.getsize(path),
                                    "note": note, **found})
                    print(f"{name}: measured", file=sys.stderr, flush=True)
                except (Failed, ValueError, sandbox.Crashed) as e:
                    failed = True
                    print(f"{name}: not measured: {e}", file=sys.stderr, flush=True)
        finally:
            sandbox._CHILD, sandbox.PRELOAD[:], sandbox.MAX_RESULT = was
    missing = incomplete(results, sizes)
    said = table(results, a.label, a.runs)
    if missing:
        said += f"\nNot measured: {', '.join(missing)}.\n"
    with open(os.path.join(out, "table.md"), "w", encoding="utf-8") as f:
        f.write(said)
    with open(os.path.join(out, "speed.json"), "w", encoding="ascii") as f:
        json.dump({"label": a.label, "runs": a.runs, "sizes": sizes, "results": results, "missing": missing}, f,
                  indent=1)
    print(said, end="")
    return 1 if failed or missing else 0


if __name__ == "__main__":
    sys.exit(main())
