#!/usr/bin/env python3
"""What one importer answers, called directly with every choice a person can make, so a second writer can be held to it.

  python3 -I -B tools/recorder/importer.py --code ROOT --importer csv --out DIR [--case GLOB] [--fixtures DIR]
  python3 -I -B tools/recorder/importer.py --code ROOT --importer csv --out DIR --largest
      [--memory-mb N] [--seconds N] [--answer-mb N]

A case (importer_cases/<importer>.py) is one call. It writes <out>/<case>/request.json, what is asked; answer.json, what
the importer answered or how it refused; and case.json, for compare.py. The files of the upload are written to
<out>.inputs/<case>/, as a recording holds JSON alone. --largest records nothing of that: it looks for the largest file
the importer reads inside the limits of the server's child process, and writes what it found in <out>/made.json.
README.md beside this file states the request and the answers. Exit 0: everything was recorded; 1: something failed, and
its words are in the recording; 2: nothing was recorded."""
import argparse, datetime, fnmatch, importlib.util, json, os, pickle, shutil, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE,) if p not in sys.path]
import canon, made   # noqa: E402

FIXTURES = os.path.normpath(os.path.join(HERE, os.pardir, os.pardir, "tests", "fixtures"))
CALLS = ("detect", "reads", "sniff", "refusal", "parse", "match")
CHOICES = ("mapping", "header_rows", "dates", "prefer", "saved", "reported")
MB = 1024 * 1024


def cases_of(importer):
    """importer_cases/<importer>.py, loaded under a name of its own: "csv" alone is the standard library's."""
    name = f"importer_cases_{importer}"
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "importer_cases", f"{importer}.py"))
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _no_network(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"):
        raise RuntimeError("the recorder reaches no network")


def setup(code):
    """The server from code, with nothing of the caller's own settings, and no network."""
    for var in list(os.environ):
        if var.startswith("SANGUITY_"):
            del os.environ[var]
    sys.addaudithook(_no_network)
    sys.path.insert(0, os.path.abspath(code))


def materialise(files, folder, fixtures, Fixture):
    """The upload's files written in folder: {name: path}, in the order given. None is a file that isn't there."""
    paths = {}
    for rel, content in files.items():
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise ValueError("a file's name that leaves the case's folder")
        path = paths[rel] = os.path.join(folder, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if content is None:
            continue
        if isinstance(content, Fixture):
            shutil.copyfile(os.path.join(fixtures, *content.path.split("/")), path)
            continue
        with open(path, "wb") as f:
            for piece, times in content if isinstance(content, list) else [(content, 1)]:
                piece = piece.encode("utf-8") if isinstance(piece, str) else piece
                while times:   # a megabyte or so at a time
                    some = min(times, max(1, MB // max(1, len(piece))))
                    f.write(piece * some)
                    times -= some
    return paths


def answer(request, paths):
    """What the importer answers a request (README.md), with the upload's files at paths."""
    from server import importers
    from server.importers import common, csv_labs
    call = request["call"]

    def ask():
        if call != "match" and call != "parse":
            return getattr(csv_labs, call)(paths)
        if call == "parse":
            with common.reading_heard() as reading:
                out = csv_labs.parse(paths, **{k: request[k] for k in ("mapping", "header_rows", "dates", "prefer")})
            # whether importers.check, which read() asks next, finds a problem; not its words
            return {**out, "took": sorted(reading.read), "problem": bool(importers.check(out))}
        # as importers.read matches what it sniffed with the layouts a profile remembered
        sniffed = csv_labs.sniff(paths)
        if not sniffed:
            return None
        matched = importers._match_csv_maps(sniffed, request["saved"])
        if len(matched) != len(sniffed) and len(sniffed) > csv_labs.MAX_LAYOUTS:
            raise ValueError(csv_labs.too_many(len(sniffed)))
        return {rel: m["id"] for rel, m in matched.items()}

    # as importers.read runs a parse: with the names a profile's remembered choices keep as reported
    with common.as_reported(request["reported"] or ()):
        if request["edition"] == "phone":
            with common.columns_quoted():
                return ask()
        return ask()


def _write(path, value):
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(canon.dumps(value))


def request_of(case, paths):
    """request.json's value. A header_rows of "sniffed" is what sniff() of the same code finds, as a review sends it."""
    from server.importers import csv_labs
    choices = {k: case.request.get(k) for k in CHOICES}
    if choices["header_rows"] == "sniffed":
        sniffed = csv_labs.sniff(paths)
        choices["header_rows"] = csv_labs.header_rows(sniffed) if sniffed else None
    return {"importer": "csv", "files": list(case.files), "call": case.call, **choices,
            "edition": case.request.get("edition", "server")}


def record_case(case, out, inputs, fixtures, Fixture):
    """One case's three files, and its upload's. False where it failed: something other than a refusal."""
    paths = materialise(case.files, os.path.join(inputs, *case.id.split("/")), fixtures, Fixture)
    folder = os.path.join(out, *case.id.split("/"))
    os.makedirs(folder)
    about, failed = {"files": list(case.files), "random": []}, None
    request = request_of(case, paths)
    _write(os.path.join(folder, "request.json"), request)
    try:
        said = answer(request, paths)
    except ValueError as e:   # the importer refusing, as it should
        said = canon.Refused(type(e).__name__, str(e))
    except Exception as e:
        said = failed = canon.Refused(type(e).__name__, str(e))
    _write(os.path.join(folder, "answer.json"), said)
    if failed:
        about["failed"] = {"answer": failed}
    _write(os.path.join(folder, "case.json"), about)
    return not failed


def write_made(out, code, cases, more, done=False):
    """made.py's made.json, with this recorder's own keys beside (compare.py reads none of them)."""
    made.write(out, code, cases, done=done)
    path = os.path.join(out, "made.json")
    with open(path, encoding="ascii") as f:
        value = json.load(f)
    _write(path + ".part", {**value, **more})
    os.replace(path + ".part", path)


def record(code, importer, out, inputs, fixtures, pattern=None):
    """Every case whose id matches pattern. Returns how many failed; None where no case matches."""
    module = cases_of(importer)
    cases = [c for c in module.cases() if pattern is None or fnmatch.fnmatchcase(c.id, pattern)]
    if not cases:
        return None
    named = {c.id: ["request", "answer"] for c in cases}
    if len(named) != len(cases):
        raise ValueError("two cases of one id")
    more = {"corpus": {"seed": module.SEED, "count": module.COUNT}}
    os.makedirs(out, exist_ok=True)
    write_made(out, code, named, more)
    failed = sum(not record_case(c, out, inputs, fixtures, module.Fixture) for c in cases)
    write_made(out, code, named, more, done=True)
    return failed


# ---------------------------------------------------------------- the largest file that is read

def narrow_row(i):
    return f"{_day(i)},Sodium,{i}\n"


def wide_row(i):
    return (f"{_day(i)},{i % 24:02d}:{i % 60:02d},Analyte number {i % 40},{i}.5,mg/dL,10 - 20,10,20,H,"
            f"Comprehensive metabolic panel {i % 8},Northfield Laboratory (made up),2951-2"
            + "".join(f",a note of the file's own {n}" for n in range(12)) + "\n")


def _day(i):
    return (datetime.date(2015, 1, 1) + datetime.timedelta(days=i % 3650)).isoformat()


LAYOUTS = {"narrow": ("Date,Test,Value\n", narrow_row),
           "wide": ("Date,Time,Test,Value,Unit,Reference range,Low,High,Flag,Panel,Lab,LOINC"
                    + "".join(f",Note {n}" for n in range(12)) + "\n", wide_row)}


def write_rows(path, layout, rows, most=None):
    """A file of that many rows, or of as many as fit in `most` bytes: (rows written, bytes)."""
    head, row = LAYOUTS[layout]
    size = len(head)
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write(head)
        for i in range(rows):
            line = row(i)
            if most is not None and size + len(line) > most:
                return i, size
            f.write(line)
            size += len(line)
    return rows, size


def probe(path, limits):
    """The file read as the server reads it, in its child process: (None where it was read, or what stopped it: "memory",
    "time", "answer", "file", "check", or "crash" for an error that isn't from running out; the answer's bytes; the
    seconds it took)."""
    from server import sandbox

    def run(most, memory=limits["memory_bytes"]):
        sandbox.MAX_RESULT = most
        return sandbox.run("server.importers:read", "csv", {"upload.csv": path}, False,
                           memory=memory, seconds=limits["seconds"])

    plenty = max(4 * limits["memory_bytes"], sandbox.MEMORY)
    start = time.monotonic()
    most = sandbox.MAX_RESULT
    try:
        out = run(limits["answer_bytes"])
        took = time.monotonic() - start
        if out["problems"]:
            return "check", 0, took
        return None, len(pickle.dumps(("ok", out), protocol=pickle.HIGHEST_PROTOCOL)), took
    except sandbox.Refused:
        took = time.monotonic() - start
        if took >= limits["seconds"]:
            return "time", 0, took
        try:   # read once the answer may be any size: it was the answer's
            run(4096 * MB)
            return "answer", 0, took
        except (sandbox.Refused, sandbox.Crashed, ValueError):
            # with this little memory one read is refused and the next fails in another way: its importer doesn't load,
            # and is said not to exist, or a library raises its own error
            return "memory", 0, took
    except sandbox.Crashed as e:
        took = time.monotonic() - start
        print(e.child_traceback, file=sys.stderr)
        # a library short of memory raises its own error: with several times the memory it doesn't
        try:
            run(4096 * MB, plenty)
        except sandbox.Crashed:
            return "crash", 0, took
        except sandbox.Refused:
            pass
        return "memory", 0, took
    except ValueError as e:
        took = time.monotonic() - start
        if "is larger than" in str(e):
            return "file", 0, took
        # an importer that didn't load for want of memory is said not to exist: with several times the memory it does
        try:
            run(4096 * MB, plenty)
        except sandbox.Refused:
            pass
        return "memory", 0, took
    finally:
        sandbox.MAX_RESULT = most


def largest(layout, limits, folder):
    """The most rows of a layout that are read, by doubling and then halving, to within one part in 200."""
    path = os.path.join(folder, f"{layout}.csv")
    cap, _ = write_rows(path, layout, limits["file_bytes"] // 10, most=limits["file_bytes"])
    low, high, stopped, found = 0, None, "file", (0, 0)
    rows = min(1000, cap)
    while high is None or high - low > max(1, low // 200):
        _, size = write_rows(path, layout, rows)
        why, answered, took = probe(path, limits)
        print(f"{layout}: {rows} rows, {size} bytes: {why or 'read'} in {took:.1f} s", file=sys.stderr, flush=True)
        if why is None:
            low, found = rows, (answered, took)
            if rows == cap:
                break
        else:
            high, stopped = rows, why
        rows = min(rows * 2, cap) if high is None else (low + high) // 2
    _, size = write_rows(path, layout, low)
    return {"rows": low, "bytes": size, "answer_bytes": found[0], "seconds": round(found[1], 1),
            "stopped_by": stopped, "refused_rows": high}


def record_largest(code, out, memory_mb=None, seconds=None, answer_mb=None):
    """--largest: <out>/made.json with "largest", the limits and each layout's largest file."""
    from server import sandbox
    from server.importers import csv_labs
    limits = {"memory_bytes": memory_mb * MB if memory_mb else sandbox.MEMORY, "seconds": seconds or sandbox.SECONDS,
              "answer_bytes": answer_mb * MB if answer_mb else sandbox.MAX_RESULT, "file_bytes": csv_labs.MAX_BYTES}
    found = {"limits": limits}
    with tempfile.TemporaryDirectory(prefix="rec-largest-") as folder:
        for n, layout in enumerate(LAYOUTS, 1):   # written after each, so that one that fails doesn't lose the others
            found[layout] = largest(layout, limits, folder)
            write_made(out, code, {}, {"largest": found}, done=n == len(LAYOUTS))
    return all(found[layout]["rows"] and found[layout]["stopped_by"] != "crash" for layout in LAYOUTS)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0], allow_abbrev=False)
    p.add_argument("--code", required=True, help="the checkout the server is imported from")
    p.add_argument("--importer", required=True, choices=["csv"])
    p.add_argument("--out", required=True, help="a new or empty folder")
    p.add_argument("--case", metavar="GLOB", help="only these cases")
    p.add_argument("--fixtures", default=FIXTURES, help="the folder of made-up files some cases upload")
    p.add_argument("--largest", action="store_true", help="look for the largest file that is read, and record no case")
    p.add_argument("--memory-mb", type=int, help="with --largest, in place of the server's own limit")
    p.add_argument("--seconds", type=int, help="with --largest, in place of the server's own limit")
    p.add_argument("--answer-mb", type=int, help="with --largest, in place of the server's own limit")
    a = p.parse_args(argv)
    out = os.path.abspath(a.out)
    inputs = out + ".inputs"
    for folder in (out,) if a.largest else (out, inputs):
        if os.path.exists(folder) and (not os.path.isdir(folder) or os.listdir(folder)):
            print(f"Not recording: {folder} is there already and isn't an empty folder.", file=sys.stderr)
            return 2
    setup(a.code)
    os.makedirs(out, exist_ok=True)
    if a.largest:
        if record_largest(a.code, out, a.memory_mb, a.seconds, a.answer_mb):
            return 0
        print("A layout had no file that was read, or the child failed otherwise than by running out.", file=sys.stderr)
        return 1
    failed = record(a.code, a.importer, out, inputs, os.path.abspath(a.fixtures), a.case)
    if failed is None:
        print("Not recording: no case matches.", file=sys.stderr)
        return 2
    if failed:
        print(f"{failed} case(s) failed; their words are in the recording.", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
