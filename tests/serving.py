#!/usr/bin/env python3
"""A server started as a program of its own on a data folder, for the tests to talk to (tests/client.py): Python's, as
`python -m server`, or the Rust one. Tests only: never in an image, and server/ knows nothing of any of this.

  served = serve(folder)                      served.base is its address; served.log what it printed, a line each
  served.hook(now="2026-12-11T12:00:00+00:00")   served.restart()   served.stop()

  SANGUITY_TEST_SERVER   python (the default) or rust
  SANGUITY_TEST_BINARY   the Rust one (crates/target/debug/sanguity), built with its cargo feature `hooks`

What a program must do to be started here (the Python one does it through this file; the Rust one, `<binary>` with no
arguments, does it itself, behind its cargo feature `hooks`):

  environment     HOST and PORT, where it listens. SANGUITY_DATA, SANGUITY_RECORDS, SANGUITY_BUILD, SANGUITY_LEGACY_WWW,
                  SANGUITY_WATCH_FILE, SANGUITY_BACKUPS, SANGUITY_WATCH_KEYS and SANGUITY_KEY_FILE, its folders and
                  files. SANGUITY_SERVE_STATIC=1, SANGUITY_DEMO=1, SANGUITY_TESSERACT=off, PUBLIC_ORIGINS,
                  CONNECT_ALLOW_HTTP=1 and the rest as server/ reads them. SANGUITY_TEST_HOOKS, the hooks' file
  forwarding      X-Forwarded-Proto is believed from 127.0.0.1: an https test address is said with it
  start-up file   once it listens on PORT it writes <SANGUITY_TEST_HOOKS>.started, whole (written beside, then moved
                  into place): {"pid": its process id, "port": PORT, "hooks": [the names of the hooks it knows]}
  ready           the start-up file with its own pid and port, and GET /api/healthz answering 204, within 180 seconds
  port taken      it prints words holding "address already in use" (in any case of letters) and ends
  ending          one that ends itself to be started again (Restart now), or is told to by SIGTERM, ends with 0, -15 or
                  143; any other code stays down
  standard input  a pipe nothing is written to: it ends when that closes, as it does when what started it ends
  log             standard output and error, each line as soon as it is printed: `Setup code: <code>` while there is no
                  account, and an error inside the server on a line holding ERROR
  errors          an error inside a request answers 500
  receiver        `<binary> receiver` is the Health Connect receiver (tests/protocol/receiver_harness.py), in the
                  environment watch/receiver.py reads: PORT, DATA, KEYS_FILE and SANGUITY_KEY_FILE among it

What a test changes inside a server goes through its hooks: one JSON file, named in SANGUITY_TEST_HOOKS, which the server
reads as it starts, again before each request once it has changed (the sharing and HTTPS listeners' requests too), and
within 0.2 seconds without one. With hooks, a server also reads its saved settings again for each request, as a test may
have changed them in the database. A name that isn't there, or is null, changes nothing. Beside the names, "set" counts
how often each was set ({name: count}): a value set again is put in force again.

  now                {"at": an instant, "since": the real time (epoch seconds) it was set at, "runs_on": whether it runs on}
  ca                 a certificate file to trust for a SMART Health Link's host, which may then be on this machine
  demo_limits        the requests, and the previews, an address of the demo's visitors may make
  throttle_clear     each time it is set, the wrong tries counted so far are forgotten
  tesseract_answers  what reading a scanned document gives, one after another, the last one from then on (a picture's
                     bytes as base64); set again, from the first one again
  slow_settings      seconds the answers with a person's or a profile's settings come late
  sharing_state      the words General -> Sharing port shows
  assembled          how often a profile's records were put together, counted on from the number given: written back
  env                {name: value, or null for none}: variables of the environment, changed while it runs. A program
                     reads every variable it looks at after its start through one lookup that asks the hooks first
                     (it needn't change its own environment)
  frozen             {"run", "to", "at"}: a one-click update's freeze, as server/updater.py keeps it; null lifts it. Set
                     again, it freezes again
  www                the folder the pages are served from (read as it starts only)

Both sides write the file whole, under a lock on the file beside it (.lock), so a count isn't lost.

Of tests/browser_check.py's parts, PROVEN_PARTS start their server this way; start_app refuses the others. What they
still do to the app in their own process, to be passed on or given a hook before they can:

  the Supply checks count records._assemble in the check's process (the hook `assembled` isn't connected to them)
  the sharing part opens the sharing listener from Python in the check's process
  checks of a scanned document read it themselves when the check's process has no worker
  a check of the log looks for Python's "Traceback" and "IntegrityError"
  no hook yet: a settings save held back and the order it is seen in; settings.put counted; a forced 500; the
  stand-in importer; WATCH_STORE

Run as a program itself (`serving.py --program`), this file is the Python server: the hooks put in, then server/__main__.py."""
import atexit, base64, builtins, contextlib, fcntl, http.client, io, json, os, re, runpy, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BINARY = os.path.join(ROOT, "crates", "target", "debug", "sanguity")
NAMES = ("now", "ca", "demo_limits", "throttle_clear", "tesseract_answers", "slow_settings", "sharing_state", "assembled",
         "env", "frozen", "www")
PROVEN_PARTS = ("smoke", "opening", "demo")   # tests/browser_check.py's that are shown to work with a program
DATABASE = re.compile(r"\.db(-wal|-shm)?$")
START_SECONDS = 180   # the demo makes its records as it starts
STOP_SECONDS = 15
ITSELF = (0, -signal.SIGTERM, 128 + signal.SIGTERM)   # how a program ends that was told to stop, by itself too (Restart now)


class NotServed(Exception):
    """The server couldn't be started: why, and what it printed."""


# ---------------------------------------------------------------- the hooks' file

@contextlib.contextmanager
def _locked(path):
    with open(path + ".lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_hooks(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_hooks(path, doc):
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(path + ".new", path)   # whole, or as it was


def read_databases_apart():
    """From now on a database file, its -wal or its -shm, opened here to be read is a copy another process made. Closing
    any descriptor of a file drops every lock this process holds on it, SQLite's too, and the program beside it then
    takes itself to be alone with the database."""
    real = builtins.open
    if getattr(real, "apart", False):
        return

    def opened(file, mode="r", *a, **k):
        if not (isinstance(file, (str, bytes, os.PathLike)) and set(mode) <= set("rbt")
                and DATABASE.search(os.fsdecode(file)) and os.path.isfile(file)):
            return real(file, mode, *a, **k)
        handle, copy = tempfile.mkstemp(prefix="sanguity-read-")
        try:
            subprocess.run(["cat", "--", os.fsdecode(file)], stdout=handle, check=True)
            return real(copy, mode, *a, **k)
        finally:
            os.close(handle)
            os.unlink(copy)
    opened.apart = True
    builtins.open = io.open = opened


def _as_written(hooks):
    """hooks as the file has them: now's instant with the real time it was set at, so a restart goes on from there."""
    hooks = dict(hooks)
    runs_on = hooks.pop("runs_on", True)
    if unknown := sorted(set(hooks) - set(NAMES)):
        raise ValueError(f"no such hook: {', '.join(unknown)}")
    if hooks.get("now") is not None:
        at = hooks["now"] if isinstance(hooks["now"], datetime) else datetime.fromisoformat(hooks["now"])
        if at.tzinfo is None:
            raise ValueError("now is an instant with its offset, like 2026-12-11T12:00:00+00:00")
        hooks["now"] = {"at": at.isoformat(), "since": time.time(), "runs_on": runs_on}
    return hooks


# ---------------------------------------------------------------- starting one

def binary():
    """The Rust server's path, or NotServed saying what to do about it."""
    path = os.environ.get("SANGUITY_TEST_BINARY") or BINARY
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        raise NotServed(f"SANGUITY_TEST_SERVER is rust, but there is no program at {path}: build it there with the cargo feature "
                        "hooks, or name one in SANGUITY_TEST_BINARY.")
    return path


def chosen(which=None):
    """python or rust: which, else SANGUITY_TEST_SERVER's."""
    which = which or os.environ.get("SANGUITY_TEST_SERVER") or "python"
    if which not in ("python", "rust"):
        raise NotServed(f"SANGUITY_TEST_SERVER is {which!r}: python or rust")
    return which


def _paths(data):
    """Every path a server reads, in the data folder: none of another install's."""
    at = lambda *p: os.path.join(data, *p)   # noqa: E731
    return {"SANGUITY_DATA": data, "SANGUITY_RECORDS": at("records"), "SANGUITY_BUILD": at("no-build"), "SANGUITY_LEGACY_WWW": at("www"),
            "SANGUITY_WATCH_FILE": at("watch", "daily.json"), "SANGUITY_BACKUPS": at("backups"),
            "SANGUITY_WATCH_KEYS": at("watch-keys", "keys.json"), "SANGUITY_KEY_FILE": at("keys", "data_key")}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(data, *, env={}, hooks={}, which=None):
    """A Served on the data folder, once it answers. env: variables beside this process's own ({base} in one is the
    server's address); where SANGUITY_DATA isn't this folder here, every other path is put inside it too."""
    command = [binary()] if chosen(which) == "rust" else [sys.executable, os.path.abspath(__file__), "--program"]
    return Served(command, os.path.abspath(data), env, _as_written(hooks))


class Served:
    """The running program. One that ends itself as Restart now has it do is started again, as Docker does; before_restart,
    if set, is called first. One that fails stays down."""
    def __init__(self, command, data, env, hooks):
        self.command, self.data, self.given = command, data, dict(env)
        self.log, self.before_restart = [], None
        self.proc = self.reader = self.port = None
        self.stopped, self.expected = False, True   # expected: its end is this object's doing, or it hasn't answered yet
        self.knows = []   # the hooks the program named as it started
        self.lock = threading.RLock()
        self.folder = tempfile.mkdtemp(prefix="sanguity-hooks-")
        self.hooks = os.path.join(self.folder, "hooks.json")
        write_hooks(self.hooks, hooks)
        atexit.register(self.stop)
        try:
            for tries in range(5):   # a port picked free can be taken before the program has it
                self.port = _free_port()
                try:
                    self._start()
                    break
                except NotServed as e:
                    if "address already in use" not in str(e).lower() or tries == 4:
                        raise
        except BaseException:
            self.stop()
            raise

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def pid(self):
        proc = self.proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def running(self):
        return self.pid is not None

    def _environment(self):
        here = {} if os.path.abspath(os.environ.get("SANGUITY_DATA") or os.sep) == self.data else _paths(self.data)
        for name in ("SANGUITY_KEY_FILE", "SANGUITY_WATCH_KEYS", "SANGUITY_RECORDS"):
            if name in here and name not in self.given:
                os.makedirs(here[name] if name == "SANGUITY_RECORDS" else os.path.dirname(here[name]), exist_ok=True)
        return {**os.environ, **here, **{k: v.replace("{base}", self.base) for k, v in self.given.items()},
                "HOST": "127.0.0.1", "PORT": str(self.port), "SANGUITY_TEST_HOOKS": self.hooks, "PYTHONUNBUFFERED": "1"}

    def _start(self):
        with self.lock:
            if self.stopped or self.running():   # (stopped, or started again, since this was asked)
                return
            began = len(self.log)
            self.expected = True
            self._allowed()
            with contextlib.suppress(FileNotFoundError):   # weakened: there is none before the first start
                os.remove(self.hooks + ".started")
            self.proc = subprocess.Popen(self.command, cwd=ROOT, env=self._environment(), stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            self.reader = threading.Thread(target=self._read, args=(self.proc,), daemon=True)
            self.reader.start()
            until = time.monotonic() + START_SECONDS
            while not ((said := self._said()) and self.up()):
                if self.stopped or not self.running() or time.monotonic() > until:
                    why = ("was stopped" if self.stopped else "ended" if not self.running()
                           else f"didn't answer in {START_SECONDS} seconds")
                    self._end()
                    raise NotServed(f"the server {why} ({' '.join(self.command)}):\n" + "\n".join(self.log[began:][-40:]))
                time.sleep(0.05)
            self.knows = said["hooks"]
            if missing := self._unknown(read_hooks(self.hooks)):
                self._end()
                raise NotServed(f"the server has no hook: {', '.join(missing)}")
            self.expected = False

    def _said(self):
        """What this program's start-up file says, or None while there is none of its own: another server on the port
        writes none with this one's process id."""
        try:
            said = read_hooks(self.hooks + ".started")
        except FileNotFoundError:   # weakened: not written yet; _start says so when it never is
            return None
        return said if (said.get("pid"), said.get("port")) == (self.proc.pid, self.port) else None

    def _unknown(self, hooks):
        """The names among hooks that are to change something and that the program didn't name."""
        return sorted(n for n, v in hooks.items() if n in NAMES and v is not None and n not in self.knows)

    def _allowed(self):
        """A test's own guard against connections to anything but its servers (tests/netguard.py) told of this one."""
        for name in ("netguard", "tests.netguard"):
            if name in sys.modules:
                sys.modules[name].bound.add(self.port)

    def up(self):
        """Whether it answers."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request("GET", "/api/healthz")
            return c.getresponse().status == 204
        except (OSError, http.client.HTTPException):   # weakened: no answer yet is an answer here; _start says so when none comes
            return False
        finally:
            c.close()

    def _read(self, proc):
        for line in proc.stdout:
            self.log.append(line.decode("utf-8", "replace").rstrip("\n"))
        proc.stdout.close()
        code = proc.wait()
        proc.stdin.close()
        if self.expected or proc is not self.proc or code not in ITSELF:
            return
        if self.before_restart is not None:
            self.before_restart()
        try:
            self._start()
        except NotServed as e:
            self.log.append(str(e))

    def _end(self):
        """The program, and whatever it started, gone; the last of what it printed read."""
        self.expected = True
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            until = time.monotonic() + STOP_SECONDS
            while proc.poll() is None and time.monotonic() < until:
                time.sleep(0.02)
        with contextlib.suppress(ProcessLookupError):   # weakened: nothing left of its group (itself, if it's still there, and its own children) is what's wanted
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        proc.stdin.close()
        self.proc = None
        if self.reader is not threading.current_thread():
            self.reader.join(STOP_SECONDS)

    def until(self, what, seconds=60):
        """Waits for what() to be true."""
        end = time.monotonic() + seconds
        while not what():
            if time.monotonic() > end:
                raise TimeoutError(f"not in {seconds} seconds; the server's last lines:\n" + "\n".join(self.log[-20:]))
            time.sleep(0.05)

    def hook(self, **kw):
        """Sets hooks, each as the module's words have it; now is an instant, runs_on (True without it) whether it runs on."""
        kw = _as_written(kw)
        if missing := self._unknown(kw):
            raise NotServed(f"the server has no hook: {', '.join(missing)}")
        with _locked(self.hooks):
            doc = read_hooks(self.hooks)
            times = doc.get("set", {})
            write_hooks(self.hooks, {**doc, **kw, "set": {**times, **{n: times.get(n, 0) + 1 for n in kw}}})

    def hooked(self, name):
        """A hook's value now: what the server wrote back, for a count."""
        return read_hooks(self.hooks).get(name)

    def restart(self):
        """Stopped and started again, at the same address."""
        with self.lock:
            self._end()
            self._start()

    def stop(self):
        self.expected = self.stopped = True
        with self.lock:
            self._end()
            shutil.rmtree(self.folder, True)
        atexit.unregister(self.stop)

    # as uvicorn's own Server has it, for a check that may hold either
    @property
    def should_exit(self):
        return self.stopped

    @should_exit.setter
    def should_exit(self, yes):
        if yes:
            self.stop()


# ---------------------------------------------------------------- a check written for the app in its own process

_standing = {}   # "served": the server this process's changes are passed on to


def stand_in(served):
    """Passes on to served what this process does to server/'s modules as if they were the running app's: a check written
    for the app in its own process then needs no other words. Passed on: clock.start, variables of the environment, the sign-in's and
    share links' wrong tries forgotten, a one-click update's freeze, server_settings.sharing_warning and stop_soon
    replaced, and, by starting the program again, the restart settings read again (server_settings.forget) and a key file
    that has changed (crypto.keyring.reset). Saved settings are read afresh here too."""
    from server import clock, config, server_settings as ss
    read_databases_apart()
    first = not _standing
    _standing.update(served=served, key_file=config.KEY_FILE)
    _standing["key"] = _key()
    if first:
        _pass_on()
    if clock.OFFSET:
        _tell(now=clock.now(timezone.utc))
    served.before_restart = lambda: _restart_now(ss)


def _key():
    with open(_standing["key_file"], "rb") as f:   # the program's, whichever this process reads meanwhile
        return f.read()


def _tell(**kw):
    served = _standing["served"]
    if not served.stopped:
        served.hook(**kw)


def _tell_env(name, value):
    _tell(env={**(_standing["served"].hooked("env") or {} if not _standing["served"].stopped else {}), name: value})


def _pass_on():
    from server import calendar, clock, crypto, db as dbm, security, server_settings as ss, settings, share_links, updater
    settings.SAVED_SECONDS = -1
    starts = clock.start

    def start(instant):
        offset = starts(instant)
        _tell(now=clock.now(timezone.utc) if instant is not None else None)
        return offset
    clock.start = start

    class Environment(type(os.environ)):
        def __setitem__(self, name, value):
            super().__setitem__(name, value)
            _tell_env(name, value)

        def __delitem__(self, name):
            super().__delitem__(name)
            _tell_env(name, None)
    os.environ.__class__ = Environment

    class Tries(dict):
        def clear(self):
            super().clear()
            _tell(throttle_clear=time.time())

    def forgets(throttle):
        clear = throttle.clear

        def told(*keys):
            clear(*keys)
            _tell(throttle_clear=time.time())
        throttle._fails, throttle.clear = Tries(throttle._fails), told
    for throttle in (security.throttle, share_links.throttle, calendar.throttle):
        forgets(throttle)

    def frozen():   # (the program lifts it itself as an update ends: as kept in the database, then)
        db = dbm.connect()
        try:
            return updater._frozen if dbm.meta_get(db, updater.META) else None
        finally:
            db.close()

    def then_told(f):
        def told(*a, **k):
            f(*a, **k)
            _tell(frozen=updater._frozen)
        return told
    updater.freeze, updater.thaw, updater.frozen = then_told(updater.freeze), then_told(updater.thaw), frozen

    warning, forget = ss.sharing_warning, ss.forget
    _standing["stop_soon"] = ss.stop_soon

    class Module(type(ss)):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "sharing_warning":
                _tell(sharing_state=None if value is warning else value({}))
    ss.__class__ = Module

    resets = crypto.keyring.reset

    def reset():
        resets()
        if not _standing["served"].stopped and _key() != _standing["key"]:
            _standing["key"] = _key()
            _standing["served"].restart()
    crypto.keyring.reset = reset

    def forgotten():
        forget()
        if not _standing["served"].stopped:
            _standing["served"].restart()
    ss.forget = forgotten


def _restart_now(ss):
    """Restart now ended the program: this process's stop_soon is called as the app's would have been, where a check has
    replaced it; the settings file is left as the program left it, for its own next start to try."""
    if ss.stop_soon is _standing["stop_soon"]:
        return
    was = None
    if os.path.exists(ss.path()):
        with open(ss.path(), "rb") as f:
            was = f.read()
    ss.stop_soon()
    if was is not None:
        with open(ss.path(), "wb") as f:
            f.write(was)


# ---------------------------------------------------------------- the Python server's side

class Hooks:
    """The hooks put in, in the program that is the Python server: server/'s own names replaced, as the tests that run it
    in their own process do."""
    def __init__(self, path):
        self.path, self.sig, self.now, self.read = path, None, {}, 0
        self.lock = threading.Lock()
        self.was = {}   # what each name was before it was replaced

    def install(self):
        """Before the app is imported (server/__main__.py reads the restart settings first): the variables and the pages'
        folder; the rest as an app is handed to what serves it."""
        doc = read_hooks(self.path)
        self._env(doc.get("env"))
        from server import config
        if doc.get("www"):
            config.WWW_DIRS = (doc["www"], *config.WWW_DIRS)
        self._listen()

    def _listen(self):
        """Each app given to uvicorn (the plain port's, the sharing port's, built-in HTTPS's) looks at the hooks before
        each request; the plain port's, once it listens, writes the start-up file."""
        import uvicorn
        configured, startup, watching = uvicorn.Config.__init__, uvicorn.Server.startup, []

        def config(made, app, *a, **k):
            from server import settings

            async def looked(scope, receive, send):
                self.look()
                settings.forget_saved()   # once a request: at every lookup it would slow each answer by 20 ms or so
                await app(scope, receive, send)
            self.look()
            if not watching:
                watching.append(threading.Thread(target=self._watch, name="test-hooks", daemon=True))
                watching[0].start()
            configured(made, looked, *a, **k)

        async def started(server, sockets=None):
            await startup(server, sockets)
            port = int(os.environ.get("PORT", "0"))
            if server.started and server.config.port == port:
                write_hooks(self.path + ".started", {"pid": os.getpid(), "port": port, "hooks": list(NAMES)})
        uvicorn.Config.__init__, uvicorn.Server.startup = config, started

    def _watch(self):
        while True:
            time.sleep(0.2)
            self.look()

    def look(self):
        """The file read again if it has changed, and what's new in it put in force."""
        with self.lock:
            st = os.stat(self.path) if os.path.exists(self.path) else None   # (gone as the test ends)
            sig = st and (st.st_ino, st.st_mtime_ns, st.st_size)
            if sig and sig != self.sig:
                if self.sig is None:
                    self._replace()
                self.sig = sig
                new = read_hooks(self.path)
                old, self.now = self.now, new
                for name in NAMES:
                    times = new.get("set", {}).get(name), old.get("set", {}).get(name)
                    if (new.get(name) != old.get(name) or times[0] != times[1]) and hasattr(self, "_" + name):
                        getattr(self, "_" + name)(new.get(name))
            self._clock()

    def _replace(self):
        """Once: the functions that ask the hooks as they're called."""
        from server import ocr, records, routes_settings, server_settings, settings

        def late(f):
            def slow(*a, **k):
                got = f(*a, **k)
                time.sleep(self.now.get("slow_settings") or 0)
                return got
            return slow
        settings.merged, routes_settings._user_values = late(settings.merged), late(routes_settings._user_values)
        layout, assemble, warning = ocr.layout, records._assemble, server_settings.sharing_warning

        def answered(*a, **k):
            answers = self.now.get("tesseract_answers")
            if not answers:
                return layout(*a, **k)
            got = json.loads(json.dumps(answers[min(self.read, len(answers) - 1)]))
            self.read += 1
            for page in got.get("pages", []):
                if page.get("picture"):
                    page["picture"] = (page["picture"][0], base64.b64decode(page["picture"][1]))
            return got

        def counted(*a, **k):
            if self.now.get("assembled") is not None:
                with _locked(self.path):
                    doc = read_hooks(self.path)
                    write_hooks(self.path, {**doc, "assembled": doc["assembled"] + 1})
            return assemble(*a, **k)

        def shared(values):
            said = self.now.get("sharing_state")
            return warning(values) if said is None else said
        ocr.layout, records._assemble, server_settings.sharing_warning = answered, counted, shared

    def _clock(self):
        from server import clock
        now = self.now.get("now")
        real = self.was.setdefault("time", clock.time)
        if now is None:
            if clock.OFFSET or clock.time is not real:
                clock.OFFSET, clock.time = 0, real
            return
        at = datetime.fromisoformat(now["at"]).timestamp()
        clock.OFFSET = at - (now["since"] if now["runs_on"] else time.time())
        clock.time = real if now["runs_on"] else lambda: at

    def _ca(self, file):
        from server import shl
        shl.ALLOW_PRIVATE, shl.CA_FILE = file is not None, file

    def _demo_limits(self, most):
        from server import demo_limits as d
        was = self.was.setdefault("demo_limits", (d.REQUESTS, d.PREVIEWS))
        d.REQUESTS, d.PREVIEWS = was if most is None else (most, most)

    def _throttle_clear(self, count):
        if count is None:
            return
        from server import calendar, security, share_links
        for throttle in (security.throttle, share_links.throttle, calendar.throttle):
            with throttle._lock:
                throttle._fails.clear()

    def _tesseract_answers(self, answers):
        self.read = 0

    def _env(self, env):
        for name, value in (env or {}).items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _frozen(self, frozen):
        from server import updater
        with updater._cond:
            updater._frozen = frozen
            updater._cond.notify_all()


def _end_with_input():
    """Ends the program once its standard input closes: what started it has ended, however it did."""
    while os.read(0, 4096):
        pass
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(STOP_SECONDS)
    os._exit(1)


def program():
    sys.path[0] = ROOT   # the repository's modules, never this folder's
    threading.Thread(target=_end_with_input, name="test-input", daemon=True).start()
    Hooks(os.environ["SANGUITY_TEST_HOOKS"]).install()
    sys.argv = ["server"]
    runpy.run_module("server", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--program"]:
        sys.exit("serving.py --program is the Python server, as serve() in this file starts it")
    program()
