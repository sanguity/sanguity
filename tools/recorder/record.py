#!/usr/bin/env python3
"""Writes down what a Sanguity makes of made-up files, layer by layer; README.md beside this file states the layout.

  python3 -I -B tools/recorder/record.py --code ROOT --fixtures DIR --out DIR
      [--case GLOB] [--layer NAME] [--jobs N] [--whole] [--time-limit SECONDS] [--any-versions]

ROOT holds the server/ to record, DIR the fixtures (tests/fixtures), --out a new or empty folder. Each case runs in a
process of its own with a new data folder. Exit 0: everything was recorded; 1: something failed (its words are in the
recording); 2: nothing was recorded, for the reason given."""
import argparse, concurrent.futures, ctypes, dataclasses, fnmatch, hashlib, importlib.util, logging, os, re
import json, pickle, shutil, signal, subprocess, sys, tempfile
from importlib import metadata
from json.encoder import encode_basestring_ascii

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE, os.path.dirname(HERE)) if p not in sys.path]   # canon, still; make_samples
sys.modules.setdefault("record", sys.modules[__name__])   # a case or layer that imports this gets the one running
import canon, made, still   # noqa: E402

SEED = 1
LARGE = 1024 ** 2   # a layer's text past this is written as counts and hashes, but for --whole
KEY = bytes(range(32))             # the recorder's own data key and pepper, for data folders thrown away after
PEPPER = bytes(range(32, 64))
PASSWORD = "harbour lantern pebble crow"
UID = "f1c7f1c7f1c7f1c7f1c7f1c7f1c7f1c7"
STEP = 60   # the clock moves on by this at each upload of a case after its first, so that the newer of two is newer
TIME_LIMIT = 1800   # seconds a case's process may take
# what server/jobs.py logs, as an ERROR, for a file that couldn't be read: with one of these exceptions it is the
# server refusing the file, as it should, and fails nothing (by name: any other, a crash among them, does)
JOB_LOGGER = "sanguity.jobs"
JOB_FAILED = "import job %s (profile %s, upload %s) failed while %s"
REFUSALS = ("ValueError", "Failed", "Refused")
# every folder and file the server is told of: a case's process refuses to run with one outside its work folder
FOLDERS = ("DATA_DIR", "BUILD_DIR", "RECORDS_DIR", "LEGACY_WWW", "WATCH_FILE", "KEY_FILE", "BACKUP_DIR", "WATCH_KEYS",
           "WATCH_STORE")


@dataclasses.dataclass(frozen=True)
class Case:
    id: str
    zone: str
    instant: float
    load: object   # load(run) leaves the profile ready


class Failed(Exception):
    """A layer or a case that couldn't do all it should. value: what a layer did get, written instead of the words."""

    def __init__(self, words, value=None):
        super().__init__(words)
        self.value = value


class Run:
    """What a case's load() and every layer's record() get."""

    def __init__(self, db, pid, uid, given, work, instant, move):
        self._instant, self._move = instant, move
        self.db, self.pid, self.uid, self.given = db, pid, uid, given
        self.job = None       # the last upload's job, as jobs.get gave it once it was saved (or where it stopped)
        self.before = []      # ...and its reviews before that, in order
        self.earlier = []     # [{"reviews", "saved"}]: before and job of each upload ahead of the last, in order
        self.folder = None    # a copy of the last upload's files as the job read them (zips unpacked)
        self._work, self._files, self._choices, self._uploads = work, [], [], 0

    def upload(self, source, answers=None):
        """The folder's files (or the one file) down the path a person's upload takes: uploaded and kept (keep), read,
        everything offered chosen where the review offers a choice, and saved, with answers (jobs.confirm's) where given.
        Returns the job; run.job and run.before too."""
        from server import jobs, uploads
        db, pid, uid = self.db, self.pid, self.uid
        if self._uploads:
            self._move(self._instant + STEP * self._uploads)
            self.earlier.append({"reviews": self.before, "saved": self.job})
            self.job, self.before = None, []
        self._files += [rel for rel, _ in _files(source)]   # noted first: a refused upload's case.json names them
        upload = self.keep(source)
        self._uploads += 1
        self.folder = os.path.join(self._work, "read", str(self._uploads))
        with uploads.open_plain(db, pid, upload) as files:
            for rel, path in files.items():
                target = os.path.join(self.folder, *rel.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(path, target)
        jid = jobs.submit(db, pid, upload, uid)
        jobs.run(jid)
        job = jobs.get(db, pid, jid, uid)
        self.before = [job]
        if job["state"] == "preview" and job["choices"] and (pick := _everything(job["choices"])):
            self._choices.append(pick)
            jobs.reread(db, pid, jid, None, choose=pick)
            jobs.run(jid)
            job = jobs.get(db, pid, jid, uid)
            self.before.append(job)
        if job["state"] == "preview" and not job["columns"]:   # (columns to match first: it waits, as it would)
            jobs.confirm(db, pid, jid, uid, **(answers or {}))
            jobs.run(jid)
            job = jobs.get(db, pid, jid, uid)
        self.job = job
        return job

    def keep(self, source):
        """The folder's files (or the one file) uploaded and kept as routes_uploads.finish_upload keeps an upload that's
        finished, not read by an import: an Apple Health export without what isn't to be kept, an export of Sanguity's
        without its activity log (and its cycle records while tracking is off). Returns the upload's id. One that can't
        be written again is removed, and raises, as the route does."""
        from server import cycle_tracking, export, uploads
        db, pid, uid = self.db, self.pid, self.uid
        upload = uploads.create(db, pid, uid)
        for rel, path in _files(source):
            with open(path, "rb") as f:
                uploads.add_file(db, pid, upload, rel, f)
        uploads.finish(db, pid, upload)
        with uploads.account_rewrites(uid):
            try:
                cycle_tracking.strip_uploads(db, pid, upload, on=cycle_tracking.is_on(db, pid))
            except cycle_tracking.NotRewritten as e:
                uploads.discard(db, pid, upload)
                again = ": try again once there's room" if e.status == 507 else ""
                raise uploads.UploadError(f"{e} The upload wasn't kept{again}.", e.status) from None
            export.strip_uploads(db, pid, upload)
        return upload


def _files(source):
    """[(path inside the upload, path on disk)], sorted."""
    if os.path.isfile(source):
        return [(os.path.basename(source), source)]
    import make_samples
    return make_samples.case_files(source)


def _everything(offered):
    """Every name, switch and word a review offers, chosen."""
    pick = {x["key"]: [item["name"] for item in x["items"]] for x in offered.get("lists") or []}
    pick.update({x["key"]: True for x in offered.get("flags") or []})
    if words := offered.get("words"):
        pick["words"] = [w["word"] for w in words.get("suggested") or []]
    return pick


def found(kind):
    """The modules of cases/ or layers/, by file name."""
    folder = os.path.join(HERE, kind)
    out = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".py") and not name.startswith("_"):
            spec = importlib.util.spec_from_file_location(f"recorder_{kind}_{name[:-3]}", os.path.join(folder, name))
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            if kind == "layers" and module.NAME != name[:-3]:
                raise ValueError(f"layers/{name} has another NAME than its file")
            out.append(module)
    return out


def all_cases(fixtures):
    cases = [case for module in found("cases") for case in module.cases(fixtures)]
    ids = [c.id for c in cases]
    if twice := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"Two cases have one id: {', '.join(twice)}")
    return cases


def written(value, sections, whole, work, random=()):
    """A layer's file: value in the canonical form, the work folder as <data>. Past LARGE and not whole: a count and a
    SHA-256 for each section, sections(value) -> {name: value}, or else value's own keys. The hashes are over the text
    with its values of `random` numbered (canon.Randoms), which another seed leaves as they are; the values are listed
    beside them, for the comparison to pair."""
    path = encode_basestring_ascii(work)[1:-1]

    def text(v):
        return canon.dumps(v).replace(path, "<data>")
    out = text(value)
    if whole or len(out) <= LARGE:
        return out
    parts = sections(value) if sections else value if isinstance(value, dict) else {"value": value}
    randoms = canon.Randoms(random)

    def hashed(t):
        masked, found_in = randoms.numbered(t)
        return hashlib.sha256(masked.encode("ascii")).hexdigest(), found_in
    digest, order = hashed(out)
    return text({"summarised": {
        name: {"count": len(part) if isinstance(part, (dict, list, tuple)) else None,
               "sha256": hashed(text(part))[0]}
        for name, part in parts.items()},
        "sha256": digest, "random": order})


def _write(folder, name, text):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "w", encoding="ascii", newline="\n") as f:
        f.write(text)


# ---------------------------------------------------------------- one case, in its own process

def _refused(e):
    """A failure for the recording; where it happened, without its words, to stderr."""
    from server.tracebacks import quiet_traceback
    print(quiet_traceback(e), file=sys.stderr)
    return canon.Refused(type(e).__name__, str(e))


def _layer(run, layer, out, whole, work):
    """The layer's file written; what it raised, or None."""
    refused = None
    try:
        text = written(layer.record(run), getattr(layer, "sections", None), whole, work, run.given.values)
    except Exception as e:
        refused = _refused(e)
        partial = e.value if isinstance(e, Failed) else None
        text = written(refused if partial is None else partial, None, True, work)
    _write(out, layer.NAME + ".json", text)
    return refused


def _restore(snapshot, work):
    for name in os.listdir(work):
        path = os.path.join(work, name)
        shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)
    shutil.copytree(snapshot, work, symlinks=True, dirs_exist_ok=True)


def _apart(run, layer, out, whole, work, snapshot):
    """_layer for one that writes: on the data folder as load left it, and in a forked process, so that neither what it
    writes there nor what it changes in memory is there for the next. The database has to be closed."""
    from server import db as dbm
    _restore(snapshot, work)
    receive, send = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if not child:
        code = 1
        try:
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG: it goes when the case's process is stopped
            os.close(receive)
            before, run.db = len(run.given.values), dbm.connect()
            refused = _layer(run, layer, out, whole, work)
            run.db.close()
            with os.fdopen(send, "wb") as f:
                pickle.dump((refused and (refused.kind, refused.words), run.given.values[before:]), f)
            code = 0
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)
    os.close(send)
    with os.fdopen(receive, "rb") as f:
        told = f.read()
    if os.waitpid(child, 0)[1] or not told:
        print(f"layer {layer.NAME}: its process died", file=sys.stderr)
        raise SystemExit(3)
    refused, values = pickle.loads(told)   # (from the fork just above)
    run.given.values += values
    return refused and canon.Refused(*refused)


def outside(config, work):
    """The names of config's FOLDERS that aren't inside work."""
    return [name for name in FOLDERS if not (path := getattr(config, name))
            or os.path.commonpath([work, os.path.abspath(path)]) != work]


def _check_zone(zone, instant):
    """Stop unless this process's time zone is zone: one the system doesn't know is read as UTC without a word."""
    import datetime, zoneinfo
    try:
        known = zoneinfo.ZoneInfo(zone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise SystemExit(f"{zone}: there is no such time zone") from None
    year = datetime.datetime.fromtimestamp(instant, datetime.timezone.utc).year
    for at in (instant, *(datetime.datetime(year, month, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
                          for month in (1, 7))):
        if datetime.datetime.fromtimestamp(at).astimezone().utcoffset() \
                != datetime.datetime.fromtimestamp(at, known).utcoffset():
            raise SystemExit(f"{zone}: this process's time zone isn't that one")


def one(args):
    work = args.work
    sys.path.insert(0, args.code)
    case = next(c for c in all_cases(args.fixtures) if c.id == args.one)
    _check_zone(case.zone, case.instant)
    preload = still.child(work, case.instant)
    sys.path.insert(0, preload[0])
    held = importlib.import_module(preload[1])
    held.listen()   # before the server is imported: what it says as it loads is heard too

    from server import accounts, atrest, config, crypto, db as dbm, profiles, sandbox, security
    if not os.path.abspath(accounts.__file__).startswith(os.path.join(args.code, "server", "")):
        raise SystemExit("The server imported isn't --code's.")
    if stray := outside(config, work):
        raise SystemExit(f"Not inside the case's work folder: {', '.join(stray)}")
    for name in ("records", "tmp", "keys"):
        os.makedirs(os.path.join(work, name), exist_ok=True)
    with open(config.KEY_FILE, "wb") as f:
        import base64
        f.write(base64.b64encode(KEY) + b"\n")
    given = still.hold(case.instant, SEED)
    sandbox.PRELOAD.append(preload)
    held.install()   # ...and this process, which the read layer calls importers in

    def move(instant):
        given.at(instant)
        still.child(work, instant)   # for the processes files are read in from here on
        held.INSTANT = float(instant)

    dbm.init()
    crypto.keyring.load()
    db = dbm.connect()
    dbm.meta_set(db, "pepper", crypto.enc(__import__("base64").b64encode(PEPPER).decode()))
    atrest.load_pepper(db)
    uid = accounts.create(db, "recorder", password=PASSWORD)[0]
    pid = profiles.create_profile(db, "Fictional", uid)
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (UID, pid))
    run = Run(db, pid, uid, given, work, case.instant, move)
    run.case = case.id   # for a layer that records something in some cases only

    layers = [m for m in found("layers") if args.layer in (None, m.NAME)]
    layers.sort(key=lambda m: (getattr(m, "WRITES", False), m.NAME))   # those that write, last
    watching, unwatched = [], {}
    for m in layers:
        if hasattr(m, "watch"):   # what only shows while the case loads
            try:
                watching.append(m.watch(run))
            except Exception as e:
                unwatched[m.NAME] = _refused(e)
    failed = {}
    try:
        case.load(run)
    except Exception as e:
        failed["load"] = _refused(e)
    for stop in watching:
        stop()
    out = os.path.join(args.out, *case.id.split("/"))
    snapshot = work + ".after-load"
    if any(getattr(m, "WRITES", False) for m in layers):
        run.db.close()   # all of it in the database's own file, to be copied
        shutil.copytree(work, snapshot, symlinks=True)
        run.db = dbm.connect()
    for layer in layers:
        given.seed(f"{SEED} {layer.NAME}")   # its random values don't hang on which layers ran before it
        held.hold_names()
        if refused := unwatched.get(layer.NAME):
            _write(out, layer.NAME + ".json", written(refused, None, True, work))
        elif getattr(layer, "WRITES", False):
            run.db.close()
            refused = _apart(run, layer, out, args.whole, work, snapshot)
        else:
            refused = _layer(run, layer, out, args.whole, work)
        if refused:
            failed[layer.NAME] = refused
    about = {"zone": case.zone, "instant": _iso(case.instant), "files": run._files, "choices": run._choices,
             "random": given.values}
    if os.path.exists(work + ".logged"):
        with open(work + ".logged", encoding="ascii") as f:
            about["logged"] = [json.loads(line) for line in f]
        if any(_an_error(entry) for entry in about["logged"]):
            failed["logged"] = canon.Refused("Logged", "the server logged an error: see logged")
    if failed:
        about["failed"] = failed
    _write(out, "case.json", written(about, None, True, work))   # last: a case without it died half-way
    run.db.close()
    return 1 if failed else 0


def _an_error(entry):
    """Whether this line of the log fails its case."""
    refusal = (entry["logger"], entry["message"]) == (JOB_LOGGER, JOB_FAILED) and entry["exception"] in REFUSALS
    return entry["level"] in ("ERROR", "CRITICAL") and not refusal


def _iso(instant):
    import datetime
    return datetime.datetime.fromtimestamp(instant, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- all of them

def differing(code):
    """What's installed that isn't what code's requirements.txt pins: ["pypdf 7.2.0 (pinned 7.4.1)"]."""
    out = []
    with open(os.path.join(code, "requirements.txt"), encoding="utf-8") as f:
        for line in f:
            if not (pin := re.match(r"([A-Za-z0-9_.-]+)==([^\s;\\]+)\s*(;)?", line)):
                continue
            name, version, marked = pin.groups()
            try:
                have = metadata.version(name)
            except metadata.PackageNotFoundError:
                if marked:   # for another system
                    continue
                have = "missing"
            if have != version:
                out.append(f"{name} {have} (pinned {version})")
    return out


def _env(work, zone):
    """All a case's process is given: nothing of the caller's settings reaches the server."""
    at = lambda *parts: os.path.join(work, *parts)   # noqa: E731
    env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH", "PYTHONHASHSEED", "SYSTEMROOT") if k in os.environ}
    env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8", TZ=zone, TMPDIR=at("tmp"), SANGUITY_DATA=work,
               SANGUITY_RECORDS=at("records"), SANGUITY_BUILD=at("no-build"), SANGUITY_BACKUPS=at("backups"),
               SANGUITY_WATCH_FILE=at("watch", "daily.json"), SANGUITY_WATCH_STORE=at("watch"),
               SANGUITY_WATCH_KEYS=at("watch-keys", "receiver-secrets.json"), SANGUITY_LEGACY_WWW=at("www"),
               SANGUITY_KEY_FILE=at("keys", "data_key"), SANGUITY_TESSERACT="off")
    return env


def _case(args, case):
    """(case, its process's exit code): 0, 1 with failures written, anything else: it died."""
    work = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rec-"))
    try:
        os.mkdir(os.path.join(work, "tmp"))
        # not -I, which would ignore PYTHONHASHSEED: -s -P and an environment with no other PYTHON* are the rest of it
        command = [sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--code", args.code,
                   "--fixtures", args.fixtures, "--out", args.out, "--one", case.id, "--work", work]
        if args.layer:
            command += ["--layer", args.layer]
        if args.whole:
            command.append("--whole")
        try:
            done = subprocess.run(command, env=_env(work, case.zone), stdin=subprocess.DEVNULL, cwd=work,
                                  timeout=args.time_limit)
        except subprocess.TimeoutExpired:   # (killed by run)
            return case, f"past its {args.time_limit} seconds"
        about = os.path.join(args.out, *case.id.split("/"), "case.json")
        code = done.returncode
        if code in (0, 1) and not os.path.isfile(about):   # ended without finishing: it died, whatever it says
            code = 3
        return case, code
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(work + ".after-load", ignore_errors=True)
        if os.path.exists(work + ".logged"):
            os.remove(work + ".logged")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record what a Sanguity makes of made-up files.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--fixtures", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--case", help="only the cases whose id matches")
    parser.add_argument("--layer", help="only this layer")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--whole", action="store_true", help="large layers in full")
    parser.add_argument("--time-limit", type=int, default=TIME_LIMIT, help="seconds a case may take")
    parser.add_argument("--any-versions", action="store_true",
                        help="record though the installed packages aren't the pinned ones")
    parser.add_argument("--one", help=argparse.SUPPRESS)
    parser.add_argument("--work", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.code, args.fixtures, args.out = (os.path.abspath(p) for p in (args.code, args.fixtures, args.out))
    if args.one:
        return one(args)

    def refuse(words):
        print(f"Not recording: {words}", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(args.code, "server")):
        return refuse("--code has no server folder.")
    if not args.any_versions and (other := differing(args.code)):
        return refuse("the installed packages aren't the ones the code's requirements.txt pins: "
                      f"{', '.join(other)}. Install those, or pass --any-versions.")
    if os.path.exists(args.out) and (not os.path.isdir(args.out) or os.listdir(args.out)):
        return refuse("--out is there already and isn't an empty folder.")
    if os.path.isdir(args.out + ".inputs") and os.listdir(args.out + ".inputs"):   # (cases/startup.py's folders)
        return refuse("--out's .inputs folder is there already and isn't empty.")
    cases = [c for c in all_cases(args.fixtures) if args.case is None or fnmatch.fnmatchcase(c.id, args.case)]
    if not cases:
        return refuse("no case matches --case.")
    layers = sorted(n[:-3] for n in os.listdir(os.path.join(HERE, "layers")) if n.endswith(".py") and n[0] != "_")
    if args.layer and args.layer not in layers:
        return refuse("there is no such layer.")
    os.makedirs(args.out, exist_ok=True)
    meant = {c.id: [args.layer] if args.layer else layers for c in cases}
    made.write(args.out, args.code, meant)

    failed, died = [], []
    with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
        for case, code in pool.map(lambda c: _case(args, c), cases):
            if code:
                (failed if code == 1 else died).append(case.id)
                print(f"{case.id}: {'failed, see its recording' if code == 1 else f'its process died ({code})'}",
                      file=sys.stderr)
    if not died:
        made.write(args.out, args.code, meant, done=True)
    print(f"{len(cases) - len(failed) - len(died)} of {len(cases)} cases recorded"
          + (f", {len(failed)} failed" if failed else "") + (f", {len(died)} died" if died else ""))
    return 1 if failed or died else 0


if __name__ == "__main__":
    sys.exit(main())
