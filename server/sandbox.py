"""Reading a person's file in a child process (#1186), so a file crafted to take the time or memory of whatever reads
it takes a child's, not the server's: the server keeps answering every account's requests while it runs, and a file
that needs more than MEMORY or SECONDS is refused (REFUSED) with the child stopped. As pdf_labs reads a PDF with pypdf,
for every importer: jobs reads an upload here (detect, parse and check: importers.read), and sync a connection's pull
(importers.parse_with).

The child is a new interpreter (python -I -B: no user site, environment or current directory on the path, no .pyc
written) with only the environment child_env() lists that imports this app's code from where the server's is, runs one function named by module and name, and
sends back what it returned, and any messages on the way (on_message), as pickles a restricted unpickler reads here:
plain values only (dicts, lists, tuples, sets, strings, numbers, bytes, None, and VALUES), never another class. It holds an address-space
limit of MEMORY (RLIMIT_AS, where the system has one), is killed after SECONDS, with any process it started (its own
process group), and dies with the thread that started it (Linux's parent-death signal). The settings saved in the app
are sent to it as the server holds them, so it reads the upload's zip-bomb rule as the server does and never opens the
database. What an importer raised other than a ValueError is logged where it happened (tracebacks.py), never its
message. A new process rather than a fork of the
server: a fork of a threaded server can stop in a lock another thread held (SQLite's did).

Where pipes can't be waited on (Windows), the function runs in the server's own process, as before."""
import importlib, io, os, pickle, select, signal, struct, subprocess, sys, time

from . import clock, config

MEMORY = 1536 * 1024 ** 2    # the child's address space
SECONDS = 600                # ... and how long it may take, in all
MAX_RESULT = 64 * 1024 ** 2  # what it may send back at once, pickled: many times a long health record's records
REFUSED = "This file needs more time or memory to read than this server allows."
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRELOAD = []                 # (folder, module) the child imports first, calling its install() (the tests' importers)
_HEAD = struct.Struct("<Q")
# What the child is given of the server's environment: where things are (the container's own SANGUITY_ paths, config.CONTAINER's, the
# key file's among them: some jobs open the key), the language, time zone and temporary folder, and the switches the
# code it runs reads. Nothing else: not the proxy, not the secrets and tokens a compose file or .env passes the server.
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR", "SANGUITY_LAB_ALIASES", "SANGUITY_DEMO",
            "SANGUITY_SAVED_SETTINGS", "CONNECT_ALLOW_HTTP")


def child_env():
    keep = set(KEEP_ENV) | {n for n in config.CONTAINER if n.startswith("SANGUITY_")}
    return {k: v for k, v in os.environ.items() if k in keep}


class Refused(ValueError):
    """The file needed more time or memory than the child may take (or the child was killed): REFUSED."""

    def __init__(self, message=REFUSED):
        super().__init__(message)


class Crashed(RuntimeError):
    """The function raised something other than a ValueError in the child. child_traceback: where, as the child's
    tracebacks.quiet_traceback has it (frames and the exception's type, not its message), which the log adds."""

    def __init__(self, child_traceback):
        super().__init__("the function raised an exception in the child process")
        self.child_traceback = child_traceback


# ... and these, which an importer's records hold as they are in the server's process
VALUES = {("server.importers.fhir", "Decimal")}   # a FHIR number as written (a float that keeps its text, #205)


class _Plain(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) in VALUES:
            return getattr(importlib.import_module(module), name)
        raise pickle.UnpicklingError(f"{module}.{name} isn't a plain value")


# The child. Its frames go to a copy of the pipe it was given as stdout; stdout itself then goes to stderr, so
# nothing an importer prints is read as a frame.
_CHILD = r"""
import os, pickle, struct, sys
out = os.dup(1)
os.dup2(2, 1)
head = struct.Struct("<Q")

def send(kind, value):
    raw = pickle.dumps((kind, value), protocol=pickle.HIGHEST_PROTOCOL)
    if len(raw) > int(sys.argv[3]):
        raw = pickle.dumps(("refused", None))
    view = memoryview(head.pack(len(raw)) + raw)
    while view:
        view = view[os.write(out, view):]

try:
    import ctypes, signal
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)   # PR_SET_PDEATHSIG: killed when the thread that started it ends
except Exception:
    pass
try:
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[2]), int(sys.argv[2])))
except Exception:
    pass
try:
    job = pickle.load(sys.stdin.buffer)
    sys.path.insert(0, sys.argv[1])
    from server import config
    held = job["saved"]
    if held is not None:
        config.saved = lambda: held
    if job.get("clock"):   # (#1751) a test's clock (clock.start), as the app's: an import's "after today" is its day
        from server import clock
        clock.OFFSET = float(job["clock"])
    for folder, name in job["preload"]:
        sys.path.insert(0, folder)
        mod = __import__(name)
        getattr(mod, "install", lambda: None)()
    import importlib
    module, name = job["target"].split(":")
    fn = getattr(importlib.import_module(module), name)
    try:
        send("ok", fn(lambda message: send("message", message), *job["args"]))
    except MemoryError:
        send("refused", None)
    except ValueError as e:
        send("value", str(e))
except MemoryError:
    send("refused", None)
except BaseException as e:
    try:
        from server.tracebacks import quiet_traceback
        where = quiet_traceback(e)
    except BaseException:
        where = type(e).__qualname__
    send("crash", where)
"""


def run(target, *args, on_message=None, seconds=None, memory=None):
    """The function named by target ("package.module:name"), called as fn(send, *args) in a child process: what it
    returns, or the ValueError it raised (its message), here. send(message) calls on_message(message) here, in the
    caller's thread, while fn goes on. Raises Refused when it needs more than `memory` bytes (MEMORY) or `seconds`
    (SECONDS), or the child dies, and Crashed for any other exception. args go to it pickled; what comes back is plain
    values only."""
    seconds, memory = seconds or SECONDS, memory or MEMORY
    if os.name == "nt":
        module, name = target.split(":")
        return getattr(importlib.import_module(module), name)(on_message or (lambda message: None), *args)
    job = pickle.dumps({"target": target, "args": args, "saved": config.saved() if config.saved is not None else None,
                        "preload": list(PRELOAD), "clock": clock.OFFSET}, protocol=pickle.HIGHEST_PROTOCOL)
    p = subprocess.Popen([sys.executable, "-I", "-B", "-c", _CHILD, ROOT, str(memory), str(MAX_RESULT)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True, start_new_session=True,
                         env=child_env())
    end = time.monotonic() + seconds
    try:
        try:
            p.stdin.write(job)
            p.stdin.close()
        except BrokenPipeError:
            raise Refused() from None
        fd = p.stdout.fileno()
        while True:
            head = _read(fd, _HEAD.size, end)
            if head is None:   # gone without a word: killed (out of memory, by the system) or crashed outright
                raise Refused()
            (n,) = _HEAD.unpack(head)
            if n > MAX_RESULT:
                raise Refused()
            raw = _read(fd, n, end)
            if raw is None:
                raise Refused()
            kind, value = _Plain(io.BytesIO(raw)).load()
            if kind == "message":
                if on_message:
                    on_message(value)
                continue
            if kind == "ok":
                return value
            if kind == "value":
                raise ValueError(value)
            if kind == "crash":
                raise Crashed(value if isinstance(value, str) else "")
            raise Refused()
    finally:
        try:   # past its time, or done with: it, and whatever it started (pdf_labs' reader), its own group
            os.killpg(p.pid, signal.SIGKILL)   # before wait(): until it's reaped, its pid is the group's
        except (ProcessLookupError, PermissionError):
            pass
        p.wait()
        p.stdout.close()


def _read(fd, n, end):
    """n bytes from the pipe, or None at its end; Refused once `end` has passed."""
    out, got = [], 0
    while got < n:
        left = end - time.monotonic()
        waiting = select.poll()   # not select(): it refuses a descriptor past 1,023, which a busy server has
        waiting.register(fd, select.POLLIN)
        if left <= 0 or not waiting.poll(left * 1000):
            raise Refused()
        piece = os.read(fd, min(n - got, 1 << 20))
        if not piece:
            return None
        out.append(piece)
        got += len(piece)
    return b"".join(out)
