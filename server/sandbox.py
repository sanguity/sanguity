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

Where pipes can't be waited on (Windows), the function runs in the server's own process, as before.

In phone mode (config.PHONE) there's no child: the phone app gives a reader (`reader`), run hands it the job and the
person's files as two open files, and takes frames of JSON and bytes back through a pipe (reader.py). What it says is
as untrusted as the child's. Without a reader nothing is read: never in the app itself."""
import contextlib, importlib, importlib.util, io, os, pickle, re, select, signal, struct, subprocess, sys, tempfile, threading, time

from . import clock, config

MEMORY = 1536 * 1024 ** 2    # the child's address space
SECONDS = 600                # ... and how long it may take, in all
MAX_RESULT = 64 * 1024 ** 2  # what it may send back at once, pickled: many times a long health record's records
REFUSED = "This file needs more time or memory to read than this server allows."
PHONE_REFUSED_SAID = "This file needs more time or memory to read than this phone allows."
NO_READER_SAID = "Sanguity couldn't open its file reader on this phone, so nothing was read."
STOPPED_SAID = "You stopped it."
BUSY_SAID = "A file is being read. Try again when it's done."
DRAWING_SAID = "Another page is being drawn. Try again."
# Set by the phone app: given the job and the person's files, both open, it starts a reader and returns the pipe to read
# (closed here) and what stops the reader (called once done with it, whatever came of it). It keeps copies of its own of the
# files, so both are closed at once. OSError when it can't start.
reader = None
START_SECONDS = 30           # how long a reader may take to say that it's up
MOST_WORDS = 64 * 1024       # the longest a refusal's words, or where it crashed, may be, in bytes
MOST_SAID = 4000             # ... and the most of a reader's words that's shown, in characters (told)
SLICE, SLICE_MOST = 1, 2     # seconds: a wait on the reader is this long, and counted as at most that (_Answer)
ASIDE_RESULT = 1024          # the most bytes a page's or a count's result may be: null or a few characters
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
    """The file needed more time or memory than the child may take (or the child was killed): REFUSED. In phone mode also
    what a reader says that it never would of an honest file (PHONE_REFUSED_SAID)."""

    def __init__(self, message=None):
        super().__init__(message or (PHONE_REFUSED_SAID if config.PHONE else REFUSED))


class Late(Refused):
    """(phone mode) A reader that ran out of its time, which it may not another time."""


class NoReader(ValueError):
    """(phone mode) No reader, or none that started: nothing was read."""

    def __init__(self):
        super().__init__(NO_READER_SAID)


class Stopped(ValueError):
    """(phone mode) stop() ended what was being read."""

    def __init__(self):
        super().__init__(STOPPED_SAID)


class Busy(ValueError):
    """(phone mode) A page or a count that didn't get its turn in time: an import is being read, or waits before it, or only
    another page is drawn."""

    def __init__(self, imports):
        super().__init__(BUSY_SAID if imports else DRAWING_SAID)


class GaveWay(ValueError):
    """(phone mode) What was read in the background made way (run's gives_way): nothing is wrong with the file."""

    def __init__(self):
        super().__init__("something else is being read")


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


def run(target, *args, on_message=None, seconds=None, memory=None, most=MAX_RESULT, wait=None, gives_way=None):
    """The function named by target ("package.module:name"), called as fn(send, *args) in a child process: what it
    returns, or the ValueError it raised (its message), here. send(message) calls on_message(message) here, in the
    caller's thread, while fn goes on. Raises Refused when it needs more than `memory` bytes (MEMORY) or `seconds`
    (SECONDS), or the child dies, and Crashed for any other exception. args go to it pickled; what comes back is plain
    values only. In phone mode through `reader`, which has a memory limit of its own: fn's bytes come as they are,
    `most` is the most bytes its messages may take in all, and NoReader and Stopped are raised too.
    wait: for a page to look at or a count of them, which is no import's: it lets each import that waits go first, and is Busy
    without its turn after that many seconds; stop() leaves it alone, and it says nothing but bytes and a short result. None,
    an import's: it waits its turn however long that takes. `seconds` count from its turn.
    gives_way: for what's read in the background, a function that says whether it may go on, asked holding _turns: it never
    waits for a turn, and raises GaveWay unless nothing else is read or added (quiet), or as soon as anything else is, or
    give_way() is called. It says nothing but its result, of `most` bytes."""
    seconds, memory = seconds or SECONDS, memory or MEMORY
    if config.PHONE:
        return _by_reader(target, args, on_message or (lambda message: None), seconds, most, wait, gives_way)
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


# ---------------------------------------------------------------- the phone app's reader

NAMELESS = "sanguity-read-"   # nameless()'s, for the moment each has a name


@contextlib.contextmanager
def nameless():
    """(a file to write, the same one open for reading only): in the temporary folder, its name gone before anything is
    written, so nothing plain is left there whatever stops the app. The caller closes the first once it's written."""
    fd, path = tempfile.mkstemp(prefix=NAMELESS)
    with os.fdopen(fd, "wb") as out:
        try:
            read = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        finally:
            os.unlink(path)
        try:
            yield out, read
        finally:
            os.close(read)


# One reader at a time: each may take much of a phone's memory. All of these are read and changed holding _turns.
_turns = threading.Condition()   # told as a turn ends, and of a stop
_answers = set()             # what's being read now or waits its turn, for stop()
_reading = None              # the one of them that has its turn
_waiting = []                # those that wait for theirs, in the order they asked
_names = set()               # the names there are now (named)
_mine = threading.local()    # .name: whose what this thread has read is


class _Name:
    def __init__(self, name):
        self.name, self.stopped = name, False


@contextlib.contextmanager
def named(name):
    """(phone mode) What this thread has read in the block is an import's of this name, for stop(). Gives an object whose
    .stopped says whether it was stopped, also between two readings; what it would read after that raises Stopped."""
    its, before = _Name(name), getattr(_mine, "name", None)
    with _turns:
        _names.add(its)
        _make_way()
    _mine.name = its
    try:
        yield its
    finally:
        _mine.name = before
        with _turns:
            _names.discard(its)
            _turns.notify_all()


def stop(name=None):
    """(phone mode) End the import of this name (named), or with None every one: how many readings it ended, being read or
    waiting their turn, each raising Stopped; None where there's no import of that name. Never a page being drawn, a count, nor
    what's read in the background."""
    with _turns:
        names = [n for n in _names if name is None or n.name == name]
        for n in names:
            n.stopped = True
        ending = [a for a in _answers if a.imports and (name is None or a.name in names)]
        for a in ending:
            a.stop()
        _turns.notify_all()
        return len(ending) if ending or names else None


def _quiet():
    return _reading is None and not _waiting and not _names


def quiet(may):
    """(phone mode) Waits until nothing is being read or added, or until may() says no (told by give_way): may()'s answer."""
    with _turns:
        _turns.wait_for(lambda: not may() or _quiet())
        return may()


def give_way():
    """(phone mode) End what's being read in the background, and have quiet ask again."""
    with _turns:
        _make_way()
        _turns.notify_all()


def _make_way():
    if _reading is not None and _reading.gives_way:
        _reading.stop()


def _files_of(value):
    """The open file each Handed in a job's arguments is a span of."""
    from .handed import Handed
    if isinstance(value, Handed):
        return {value.fd}
    if isinstance(value, (list, tuple, dict)):
        return set().union(*map(_files_of, value.values() if isinstance(value, dict) else value))
    return set()


# What a reader needs of the settings: the importers' and the unpacking's limits, nothing else the app holds
_GIVEN = ("UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES", "UPLOAD_MAX_ZIP_RATIO")


def _next():
    """Whose turn it is: with nothing being read, the import that asked first, then the page or count that did."""
    if _reading is None:
        return next((a for a in _waiting if a.wait is None), _waiting[0] if _waiting else None)


@contextlib.contextmanager
def _in_turn(answer):
    """One reader at a time, answer's from here until the block ends and its reader with it (_Answer.close)."""
    global _reading
    with _turns:
        if answer.gives_way and not (_quiet() and answer.gives_way()):
            raise GaveWay()
        _waiting.append(answer)
        _make_way()
        try:
            came = _turns.wait_for(lambda: answer.stopped or _next() is answer, answer.wait)
            if answer.stopped:
                raise answer.ended()
            if not came:
                raise Busy(any(a.imports for a in _answers))
            _reading = answer
        finally:
            _waiting.remove(answer)
            _turns.notify_all()   # (another may be next now that this one isn't)
    try:
        yield
    finally:
        try:
            answer.close()
        finally:   # whatever ending its reader did
            with _turns:
                _reading = None
                _turns.notify_all()


def _by_reader(target, args, on_message, seconds, most, wait, gives_way):
    from . import reader as frames
    if reader is None:
        raise NoReader()
    job = frames.encode({"target": target, "args": args, "settings": {k: config.setting(k) for k in _GIVEN},
                         "clock": clock.OFFSET})
    with _Answer(wait, getattr(_mine, "name", None), gives_way) as answer, _in_turn(answer):
        with nameless() as (f, job_fd), nameless() as (_, none):
            f.write(job)
            f.close()
            of = _files_of(args) or {none}
            if len(of) != 1:
                raise TypeError("a job's files are spans of one open file")
            try:
                answer.start(*reader(job_fd, *of))
            except OSError:
                raise NoReader() from None
        try:
            return answer.heard(on_message, seconds, most)
        finally:
            with _turns:
                _answers.discard(answer)
                if answer.stopped:   # as its last word came, whatever that was: stop() said that this ended
                    raise answer.ended()


def _now():
    return time.monotonic()


class _Answer:
    """What a reader says, taken a frame at a time: each kind only where it may come and no longer than it may be, or
    Refused. The time it may take is the app's own running time: a phone can pause an app for an hour, so the wait is in
    slices of SLICE, each counted as at most SLICE_MOST however long the clock says it was."""

    def __init__(self, wait=None, name=None, gives_way=None):
        self.wait, self.name, self.gives_way = wait, name, gives_way   # (run's; named's; run's)
        self.imports = wait is None and gives_way is None
        self.pipe, self.end, self.stopped = None, None, False
        self.woken, self.wake = os.pipe()   # stop(), from another thread, ends a wait at once
        self.spent, self.last = 0.0, _now()

    def __enter__(self):
        with _turns:
            _answers.add(self)
            if self.imports and self.name and self.name.stopped:
                self.stop()
        return self

    def __exit__(self, *_):
        with _turns:   # stop() writes to it no more
            _answers.discard(self)
        self.close()
        os.close(self.woken)
        os.close(self.wake)

    def close(self):
        """Its reader ended, if one was started."""
        if self.pipe is not None:
            pipe, self.pipe = self.pipe, None   # (gone from here on, whatever ending it does)
            try:
                os.close(pipe)   # first: a reader waiting to write to it goes on, to be stopped
            finally:
                self.end()

    def start(self, pipe, end):
        self.pipe, self.end, self.last = pipe, end, _now()   # (its time is counted from here: not its wait for a turn)

    def stop(self):
        if not self.stopped:
            self.stopped = True
            os.write(self.wake, b"x")

    def ended(self):
        return GaveWay() if self.gives_way else Stopped()

    def _wait(self, limit):
        """Until the pipe has something to read, or has ended; False past the limit, in seconds counted."""
        waiting = select.poll()
        waiting.register(self.pipe, select.POLLIN)
        waiting.register(self.woken, select.POLLIN)
        while True:
            ready = waiting.poll(1 + 1000 * min(SLICE, max(limit - self.spent, 0)))
            now = _now()
            self.spent, self.last = self.spent + min(max(now - self.last, 0), SLICE_MOST), now
            if self.stopped:
                raise self.ended()
            if self.spent > limit:
                return False
            if ready:
                return True

    def _bytes(self, n, limit):
        """The next n bytes, or None if the pipe ended first; Late once the time is up. Kept in one piece, so they take
        their own size however small the parts they come in are."""
        out = bytearray()
        while len(out) < n:
            if not self._wait(limit):
                raise Late()
            piece = os.read(self.pipe, min(n - len(out), 1 << 20))
            if not piece:
                return None
            out += piece
        return out

    def _next(self, limit, longest):
        """(kind, body) of the next frame; Refused for one of a kind that isn't in longest ({kind: its body's most
        bytes}), one longer than that, or none."""
        from .reader import HEAD
        head = self._bytes(HEAD.size, limit)
        n, kind = HEAD.unpack(head) if head else (0, None)
        if not 1 <= n <= 1 + longest.get(kind, -1):
            raise Refused()
        body = self._bytes(n - 1, limit)
        if body is None:
            raise Refused()
        return kind, body

    def heard(self, on_message, seconds, most):
        """What the function returned, or its ValueError (run). Its messages take at most `most` bytes in all."""
        from . import reader as frames
        try:
            self._next(min(START_SECONDS, seconds), {frames.UP: 0})
        except Refused:   # not up in time, gone, or something else in its place
            raise NoReader() from None
        while True:
            longest = {frames.MESSAGE: min(most, MAX_RESULT), frames.PIECE: min(most, frames.PIECE_BYTES),
                       frames.RESULT: MAX_RESULT, frames.WORDS: MOST_WORDS, frames.CRASHED: MOST_WORDS}
            if self.wait is not None:
                longest.update({frames.MESSAGE: -1, frames.RESULT: ASIDE_RESULT})   # (no JSON that would take memory)
            if self.gives_way:
                longest.update({frames.MESSAGE: -1, frames.PIECE: -1, frames.RESULT: most})
            kind, body = self._next(seconds, longest)   # (its "refused", and anything unknown, is refused there)
            if kind == frames.PIECE:
                value = bytes(body)
            else:
                try:
                    value = frames.decode(body)
                except (ValueError, RecursionError):
                    raise Refused() from None
            if kind == frames.RESULT:
                return value
            if kind in (frames.PIECE, frames.MESSAGE):
                most -= max(len(body), 1)
                on_message(value)
                continue
            if not isinstance(value, str):
                raise Refused()
            raise ValueError(told(value)) if kind == frames.WORDS else Crashed(_places(value))


_CONTROLS = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")   # all but a line break


def told(text):
    """A reader's words as they may be shown: without control characters and direction controls (bidi.strip), a tab a
    space, at most MOST_SAID characters, a lone surrogate U+FFFD (what's kept of them is encrypted as UTF-8)."""
    from .bidi import strip
    from .crypto import mended
    return strip(_CONTROLS.sub("", mended(text).replace("\t", " ")))[:MOST_SAID]


_PLACE = re.compile(r'File "[^"\n]*?(server/(?:importers/(?:pdf_layouts/)?)?[a-z0-9_]+)\.py", line ([0-9]{1,5}),')


def _places(text):
    """Where a reader crashed, as the log may have it: the engine's own files and line numbers in it, the last 12, and not
    a word more. The rest is whatever the file made it say."""
    out = []
    for path, line in _PLACE.findall(text)[-12:]:
        with contextlib.suppress(ImportError):
            if importlib.util.find_spec(path.replace("/", ".")):
                out.append(f"{path}.py:{line}")
    return "\n".join(out)
