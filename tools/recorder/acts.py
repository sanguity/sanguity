#!/usr/bin/env python3
"""What the server writes for each action, so a second writer can be held to it: a profile's rows, then each request
with its answer and the rows and files it changed. README.md beside this file states the layout.

  python3 -I -B tools/recorder/acts.py --code ROOT --fixtures DIR --out DIR --area NAME [--case GLOB] [--jobs N]
      [--time-limit SECONDS] [--any-versions] [--lines DIR]

An area's cases are cases/acts_<NAME>.py's acts_cases(). Each runs in a process of its own with a new data folder, and
writes <out>/acts/<case>/: rows.json, the profile before the first step, as the rows layer writes it; acts.json, each
step in order; and case.json, as record.py's. --lines notes, for each case, the lines of the server's files that ran.
Exit 0: everything was recorded; 1: something failed; 2: nothing recorded."""
import argparse, asyncio, base64, concurrent.futures, contextlib, fnmatch, importlib, json, os, secrets, shutil
import subprocess, sys, tempfile, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (HERE, os.path.dirname(HERE)) if p not in sys.path]
sys.modules.setdefault("acts", sys.modules[__name__])   # a case file importing this gets the one running
import canon, made, phone, record, still   # noqa: E402

SEED = 1
TICK = 60   # the clock moves on by this before each request that may write
# the accounts a step is made by: the profile's owner, an editor and a viewer of it, someone it isn't shared with, and
# an admin it isn't shared with either. A step by None is signed in as no one
PEOPLE = ("owner", "editor", "viewer", "none", "admin")
NAMES = {"owner": "recorder"}
# the data folder's own folders that no step's files are looked for in (the keys, what is only passing), and what of an
# answer's headers is left out: its length, which says no more than the answer and counts the writer's own spacing, and
# the server's clock, which the app doesn't set
UNKEPT = ("keys", "tmp")
UNSAID = ("content-length", "date")
# once fill() has copied a row, a list in an answer longer than LONG is written by its first and last ENDS and how many
# it has; before that every list is written whole
LONG, ENDS = 60, 3
CLIENT = ("127.0.0.1", 50000)


def body_bytes(body):
    """A request's body as sent: None, JSON, or bytes, written as {"base64"} or, long and repetitive, as
    {"parts": [[base64, times], …]}."""
    if body is None:
        return b"", None
    if isinstance(body, bytes):
        return body, {"base64": base64.b64encode(body).decode("ascii")}
    if isinstance(body, Parts):
        written = [[base64.b64encode(piece).decode("ascii"), times] for piece, times in body.parts]
        return b"".join(piece * times for piece, times in body.parts), {"parts": written}
    return json.dumps(body).encode(), body


class Parts:
    """A long body made of pieces repeated: Parts((piece, times), …)."""

    def __init__(self, *parts):
        self.parts = parts


def headers_kept(said):
    """An answer's headers as a step holds them: all but UNSAID, and each cookie by its name and attributes, never its
    value."""
    out = {name: value for name, value in said.items() if name not in (*UNSAID, "set-cookie")}
    if "set-cookie" in said:
        out["set-cookie"] = [line.partition("=")[0] + "=*" + "".join(line.partition(";")[1:])
                             for line in said["set-cookie"].split("\n")]
    return out


def shortened(value):
    """value with each list longer than LONG written {"list_of": how many, "first": [...], "last": [...]}: an answer
    that carries every record a profile may keep."""
    if isinstance(value, dict):
        return {k: shortened(v) for k, v in value.items()}
    if not isinstance(value, list):
        return value
    if len(value) > LONG:
        return {"list_of": len(value), "first": shortened(value[:ENDS]), "last": shortened(value[-ENDS:])}
    return [shortened(v) for v in value]


def answer_of(kind, raw):
    """An answer of content type kind: JSON read, a zip as its entries, anything else its bytes."""
    if kind == "application/json":
        return json.loads(raw)
    return canon.zipped(raw) if kind == "application/zip" else raw


def changed_names(was, now):
    """The names whose value in now isn't the one in was."""
    return sorted(n for n in was.keys() | now.keys() if was.get(n) != now.get(n))


class Session:
    """What a case's play(s) does things with. Before its first step it may put records in place (db, pid, records());
    after it, only steps change anything."""

    def __init__(self, work, given, held, instant, loop, app, db, pid, cookies):
        self.work_dir, self.given, self.held, self.instant = work, given, held, instant
        self.loop, self.app, self.db, self.pid, self._cookies = loop, app, db, pid, cookies
        self.case, self.start, self.steps = None, None, []
        self._known, self._files, self._n = None, None, 0
        self._others, self._filled = None, False

    # ---------------------------------------------------- what is there

    def _tables(self):
        return phone.Session.tables(self, self.db)   # every table's rows, sealed values opened

    def _kept(self):
        """{path: {"path", "sealed", "base64"}} of each file of the data folder, opened: all but UNKEPT's, the database
        and the recorder's own."""
        from server import config, crypto
        database = os.path.basename(config.DB_PATH)
        left = {still.CHILD + ".py", *(database + end for end in ("", "-wal", "-shm", "-journal"))}
        found = {}
        for folder, folders, names in os.walk(self.work_dir):
            if folder == self.work_dir:
                folders[:] = [f for f in folders if f not in UNKEPT]
                names = [n for n in names if n not in left]
            for name in names:
                path = os.path.join(folder, name)
                found[path] = {"path": path, "sealed": crypto.file_is_encrypted(path),
                               "base64": base64.b64encode(b"".join(crypto.iter_file(path))).decode("ascii")}
        return found

    def _unwatched(self):
        """{table, or table.column: its rows} of what a step's rows leave out."""
        rows = next(m for m in record.found("layers") if m.NAME == "rows")
        names = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        out = {name: sorted(repr(tuple(r)) for r in self.db.execute(f"SELECT * FROM {name}"))
               for name in names & (set(rows.LEFT_OUT) - set(phone.EXTRA))}
        for name in names & set(rows.COLUMNS):
            for column in rows.COLUMNS[name][1]:
                out[f"{name}.{column}"] = sorted(repr(tuple(r)) for r in
                                                 self.db.execute(f"SELECT id, {column} FROM {name}"))
        return out

    def _begin(self):
        if self.start is None:
            rows = next(m for m in record.found("layers") if m.NAME == "rows")
            run = types.SimpleNamespace(db=self.db, pid=self.pid, given=self.given)
            self.start = rows.record(run)
            self._known, self._files, self._others = self._tables(), self._kept(), self._unwatched()

    def _changed(self):
        """({table: {"new", "gone"}}, [files written or removed]) since the step before. A changed row is one of each."""
        tables, files = self._tables(), self._kept()
        rows = {}
        for table, now in tables.items():
            was = [canon.dumps(row) for row in self._known.get(table, ())]
            texts = [canon.dumps(row) for row in now]
            left = {}
            for text in was:
                left[text] = left.get(text, 0) + 1
            new = []
            for row, text in zip(now, texts):
                if left.get(text):
                    left[text] -= 1
                else:
                    new.append(row)
            gone = []
            for row, text in zip(self._known.get(table, ()), was):
                if left.get(text):
                    left[text] -= 1
                    gone.append(row)
            if new or gone:
                rows[table] = {**({"new": new} if new else {}), **({"gone": gone} if gone else {})}
        changed = {p for p in files.keys() | self._files.keys() if files.get(p) != self._files.get(p)}
        layer = next(m for m in record.found("layers") if m.NAME == "rows")
        written = [files[p] if p in files else {"path": p, "gone": True}
                   for p in layer._in_order(changed, rows, self.given.values)]
        self._known, self._files = tables, files
        return rows, written

    def _done(self, step):
        step["rows"], step["files"] = self._changed()
        others = self._unwatched()
        if named := changed_names(self._others, others):
            step["unwatched"] = named
        self._others = others
        self.steps.append(step)

    def _seed(self):
        self._n += 1
        self.given.seed(f"{SEED} {self.case} {self._n}")
        self.held.hold_names()

    # ---------------------------------------------------- steps

    def ask(self, by, method, path, body=None, want=200, headers=None):
        """A request by one of PEOPLE (or None, signed out) and the status it is to get: another fails the case. A path
        not starting "/" is the profile's (/api/profiles/<pid>/…). headers: ones to send besides, or with None in place
        of, the usual ones. Returns the answer."""
        if not path.startswith("/"):
            path = f"/api/profiles/{self.pid}/{path}"
        self._begin()
        if method != "GET":
            self.clock(self.instant + TICK, step=False)
        self._seed()
        data, written = body_bytes(body)
        status, said, raw = self._call(by, method, path, data, body, headers or {})
        answer = answer_of(said.get("content-type", "").partition(";")[0], raw)
        step = {"by": by, "method": method, "path": path, "body": written, "status": status, "answer": shortened(answer) if self._filled else answer,
                "answer_headers": headers_kept(said)}
        if headers:
            step["headers"] = headers
        self._done(step)
        if status != want:
            raise record.Failed(f"{by} {method} {path}: wanted {want}, got {status} {raw[:300]!r}")
        return answer

    def _call(self, by, method, path, data, body, extra):
        path, _, query = path.partition("?")
        headers = {"host": "localhost", "x-sanguity": "1", "content-length": str(len(data)),
                   "content-type": "application/octet-stream" if isinstance(body, (bytes, Parts)) else "application/json"}
        if by is not None:
            headers["cookie"] = self._cookies[by]
        headers.update(extra)
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http", "method": method,
                 "path": path, "raw_path": path.encode(), "root_path": "", "query_string": query.encode("ascii"),
                 "client": CLIENT, "server": None,
                 "headers": [(k.encode(), v.encode()) for k, v in headers.items() if v is not None]}
        return call(self.loop, self.app, scope, data)

    def step(self, name, do):
        """A change made beside the requests, do(db), recorded as what it leaves: a second writer does it its own way,
        by its name. Returns what do returned."""
        from server import records
        self._begin()
        self.clock(self.instant + TICK, step=False)
        self._seed()
        out = do(self.db)
        records.forget()
        self._done({"do": name})
        return out

    def work(self):
        """The queued jobs run as the app's worker runs them, the oldest first."""
        from server import jobs

        def run(db):
            for jid, in db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY id").fetchall():
                jobs.run(jid)
        self.step("jobs", run)

    def fill(self, table, rid, times):
        """times copies of a table's row rid put in, each with an id of its own: {"fill", "of", "times"}, not the rows,
        which a second writer makes the same way. For a limit that thousands of requests would reach."""
        from server import db as dbm, records
        self._begin()
        columns = ", ".join(c["name"] for c in self.db.execute(f"PRAGMA table_info({table})") if c["name"] != "id")
        with dbm.transaction(self.db):
            for _ in range(times):
                self.db.execute(f"INSERT INTO {table}({columns}) SELECT {columns} FROM {table} WHERE id=?", (rid,))
        records.forget()
        self._known, self._others = self._tables(), self._unwatched()
        self._filled = True
        self.steps.append({"fill": table, "of": rid, "times": times})

    def clock(self, instant, step=True):
        """The clock stands at instant from here on; step: as a step of its own, which a second writer follows."""
        self._begin()
        if instant - self.instant > TICK:   # a sign-in lasts hours: they are all as new at the later time
            now = int(instant)
            self.db.execute("UPDATE sessions SET created=?, last_seen=?, expires=?, verified_at=?", (now, now, now + 86400, now))
            self._others = self._unwatched()
        self.instant = instant
        self.given.at(instant)
        still.child(self.work_dir, instant)
        self.held.INSTANT = float(instant)
        if step:
            self.steps.append({"clock": record._iso(instant)})

    def records(self, *imports):
        """Before the first step: each of imports (in data.json's shape) saved as an upload's records are. Returns the
        imports' ids."""
        from server import db as dbm, records
        if self.start is not None:
            raise RuntimeError("records are put in place before the first step")
        with dbm.transaction(self.db):
            return [records.store(self.db, self.pid, data, "upload") for data in imports]


def call(loop, app, scope, data):
    """(status, {header: value} with each set-cookie joined by a newline, the body) of one request to the app."""
    sent, parts, done = [], [{"type": "http.request", "body": data, "more_body": False}], asyncio.Event()

    async def receive():
        if parts:
            return parts.pop(0)
        await done.wait()   # the asker stays to the answer's end: a streamed one is cut short once it has gone
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            done.set()
    try:
        loop.run_until_complete(app(scope, receive, send))
    except Exception:   # weakened: an app's error is raised once its 500 is sent, as to any ASGI server: that's the answer
        if not sent:
            raise
    headers = {}
    for key, value in sent[0]["headers"]:
        key, value = key.decode(), value.decode()
        headers[key] = f"{headers[key]}\n{value}" if key in headers else value
    return sent[0]["status"], headers, b"".join(m.get("body", b"") for m in sent[1:])


# ---------------------------------------------------------------- one case, in its own process

def _sign_in(loop, app, username):
    data = json.dumps({"username": username, "password": record.PASSWORD}).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http", "method": "POST",
             "path": "/api/login", "raw_path": b"/api/login", "root_path": "", "query_string": b"", "client": CLIENT,
             "server": None, "headers": [(b"host", b"localhost"), (b"x-sanguity", b"1"),
                                         (b"content-type", b"application/json"),
                                         (b"content-length", str(len(data)).encode())]}
    status, headers, body = call(loop, app, scope, data)
    if status != 200:
        raise SystemExit(f"{username} couldn't sign in: {status} {body!r}")
    return "; ".join(line.partition(";")[0] for line in headers["set-cookie"].split("\n"))


def _start(work, code, instant):
    """The app on a new data folder, a profile and PEOPLE signed in: a Session."""
    import logging
    sys.path.insert(0, code)
    preload = still.child(work, instant)
    sys.path.insert(0, preload[0])
    held = importlib.import_module(preload[1])
    held.listen()
    from server import accounts, atrest, config, crypto, db as dbm, main, profiles, sandbox
    if not os.path.abspath(main.__file__).startswith(os.path.join(code, "server", "")):
        raise SystemExit("The server imported isn't --code's.")
    if stray := record.outside(config, work):
        raise SystemExit(f"Not inside the case's work folder: {', '.join(stray)}")
    for name in ("records", "tmp", "keys"):
        os.makedirs(os.path.join(work, name), exist_ok=True)
    with open(config.KEY_FILE, "wb") as f:
        f.write(base64.b64encode(record.KEY) + b"\n")
    given = still.hold(instant, f"{SEED} start")
    sandbox.PRELOAD.append(preload)
    held.install()
    connect = dbm.connect

    def connected():
        db = connect()   # profiles.uid is SQLite's own random (a trigger): drawn like every other value
        db.create_function("randomblob", 1, lambda n: secrets.token_bytes(n))
        return db
    dbm.connect = connected
    logging.getLogger("sanguity.security").setLevel(logging.ERROR)   # every refusal of access is a warning there
    dbm.init()
    crypto.keyring.load()
    db = dbm.connect()
    dbm.meta_set(db, "pepper", crypto.enc(base64.b64encode(record.PEPPER).decode()))
    atrest.load_pepper(db)
    ids = {who: accounts.create(db, NAMES.get(who, who), is_admin=who == "admin", password=record.PASSWORD)[0]
           for who in PEOPLE}
    pid = profiles.create_profile(db, "Fictional", ids["owner"])
    db.execute("UPDATE profiles SET uid=? WHERE id=?", (record.UID, pid))
    for role in ("editor", "viewer"):
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (ids[role], pid, role))
    loop = asyncio.new_event_loop()
    cookies = {who: _sign_in(loop, main.app, NAMES.get(who, who)) for who in PEOPLE}
    return Session(work, given, held, instant, loop, main.app, db, pid, cookies)


def _note_lines(code, seen):
    """From here on each line of code's server/ that runs is put in seen, as (module, line)."""
    top, mon = os.path.join(code, "server", ""), sys.monitoring

    def line(at, number):
        if at.co_filename.startswith(top):
            seen.add((at.co_filename[len(top):-3], number))
        return mon.DISABLE
    mon.use_tool_id(mon.COVERAGE_ID, "acts")
    mon.register_callback(mon.COVERAGE_ID, mon.events.LINE, line)
    mon.set_events(mon.COVERAGE_ID, mon.events.LINE)


def areas():
    """{area: its case module} of cases/acts_<area>.py."""
    return {m.__name__.removeprefix("recorder_cases_acts_"): m for m in record.found("cases")
            if m.__name__.startswith("recorder_cases_acts_")}


def one(args):
    work = args.work
    instant, zone, play = next((i, z, p) for name, z, i, p in areas()[args.area].acts_cases() if name == args.one)
    record._check_zone(zone, instant)
    s = _start(work, args.code, instant)
    s.case = args.one
    seen = set()
    if args.lines:
        _note_lines(args.code, seen)
    failed = {}
    try:
        play(s)
        s._begin()
    except Exception as e:
        failed["load"] = record._refused(e)
        print(f"{args.one}: {e}", file=sys.stderr)
    out = os.path.join(args.out, *args.one.split("/"))
    for name, value in (("rows", s.start), ("acts", s.steps)):
        text = record.written(value, None, True, work)
        if len(text) > record.LARGE:   # a second writer replays these, so they can't be summed up
            failed[name] = canon.Refused("TooLarge", f"more than {record.LARGE} characters")
        record._write(out, name + ".json", text)
    about = {"zone": zone, "instant": record._iso(instant), "files": [], "choices": [], "random": s.given.values}
    if os.path.exists(work + ".logged"):
        with open(work + ".logged", encoding="ascii") as f:
            about["logged"] = [json.loads(line) for line in f]
        if any(record._an_error(x) for x in about["logged"]):
            failed["logged"] = canon.Refused("Logged", "the server logged an error: see logged")
    if failed:
        about["failed"] = failed
    record._write(out, "case.json", record.written(about, None, True, work))
    if args.lines:
        os.makedirs(args.lines, exist_ok=True)
        with open(os.path.join(args.lines, args.one.replace("/", "_") + ".json"), "w", encoding="ascii") as f:
            json.dump(sorted(seen), f)
    return 1 if failed else 0


# ---------------------------------------------------------------- all of them

def _case(args, name, zone):
    work = os.path.realpath(tempfile.mkdtemp(prefix="sanguity-rec-"))
    try:
        os.mkdir(os.path.join(work, "tmp"))
        command = [sys.executable, "-s", "-P", "-B", os.path.abspath(__file__), "--code", args.code, "--fixtures",
                   args.fixtures, "--out", args.out, "--area", args.area, "--one", name, "--work", work]
        if args.lines:
            command += ["--lines", args.lines]
        try:
            done = subprocess.run(command, env=record._env(work, zone), stdin=subprocess.DEVNULL, cwd=work,
                                  timeout=args.time_limit)
        except subprocess.TimeoutExpired:
            return name, f"past its {args.time_limit} seconds"
        code = done.returncode
        if code in (0, 1) and not os.path.isfile(os.path.join(args.out, *name.split("/"), "case.json")):
            code = 3
        return name, code
    finally:
        shutil.rmtree(work, ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(work + ".logged")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record what the server writes for each action.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--fixtures", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--area", required=True, help="the cases of cases/acts_<AREA>.py")
    parser.add_argument("--case", help="only the cases whose id matches")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--time-limit", type=int, default=record.TIME_LIMIT)
    parser.add_argument("--any-versions", action="store_true")
    parser.add_argument("--lines", help="a folder each case's run lines of server/ are written to")
    parser.add_argument("--one", help=argparse.SUPPRESS)
    parser.add_argument("--work", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.code, args.fixtures, args.out = (os.path.abspath(p) for p in (args.code, args.fixtures, args.out))
    args.lines = args.lines and os.path.abspath(args.lines)
    if args.one:
        return one(args)

    def refuse(words):
        print(f"Not recording: {words}", file=sys.stderr)
        return 2
    if not os.path.isdir(os.path.join(args.code, "server")):
        return refuse("--code has no server folder.")
    if not args.any_versions and (other := record.differing(args.code)):
        return refuse(f"the installed packages aren't the pinned ones: {', '.join(other)}.")
    if os.path.exists(args.out) and (not os.path.isdir(args.out) or os.listdir(args.out)):
        return refuse("--out is there already and isn't an empty folder.")
    if args.area not in areas():
        return refuse("there is no such area.")
    cases = [(n, z) for n, z, _, _ in areas()[args.area].acts_cases()
             if args.case is None or fnmatch.fnmatchcase(n, args.case)]
    if not cases:
        return refuse("no case matches.")
    os.makedirs(args.out, exist_ok=True)
    meant = {n: ["rows", "acts"] for n, _ in cases}
    made.write(args.out, args.code, meant)
    failed, died = [], []
    with concurrent.futures.ThreadPoolExecutor(max(1, args.jobs)) as pool:
        for name, code in pool.map(lambda c: _case(args, *c), cases):
            if code:
                (failed if code == 1 else died).append(name)
                print(f"{name}: {'failed, see its recording' if code == 1 else f'its process died ({code})'}",
                      file=sys.stderr)
    if not died:
        made.write(args.out, args.code, meant, done=True)
    print(f"{len(cases) - len(failed) - len(died)} of {len(cases)} cases recorded"
          + (f", {len(failed)} failed" if failed else "") + (f", {len(died)} died" if died else ""))
    return 1 if failed or died else 0


if __name__ == "__main__":
    sys.exit(main())
