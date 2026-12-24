"""The phone app's file reader: one job done with two open files, answered through a pipe. The app's side is sandbox.run.

What reads a person's file is kept from the records: on Android it's a process of its own that can open nothing of the
app's (serve, alone), on an iPhone, which allows no other process, a thread (in_thread). Either way it gets the job and
the person's files as open files, never a path or a key, and says what it found in frames: 8 bytes, little-endian, the
length of the rest; 1 byte, the kind; the body.
  u  it's up: the first, empty          p  bytes: a piece of a file       v  a ValueError's words (JSON string)
  m  a message (JSON)                   o  the result (JSON), the last    r  refused: out of memory, empty
                                                                          c  crashed: where (JSON string)
A file crafted to take over what reads it can make the reader say anything, so nothing it says is taken as it is: the
app checks each frame, and what's in it (docs/security-review.md, Phone mode, has the list)."""
import base64, contextlib, ctypes, functools, importlib, json, math, os, re, struct, threading

from .tracebacks import said_by_the_app
from .importers.common import Handed, Unreadable, json_cost_bytes, JSON_MEMORY

HEAD = struct.Struct("<Qc")   # a frame's length, which counts its kind, and the kind
UP, MESSAGE, PIECE, RESULT, WORDS, REFUSED, CRASHED = b"u", b"m", b"p", b"o", b"v", b"r", b"c"
PIECE_BYTES = 1 << 20         # a p frame's most
MEMORY = 1536 * 1024 ** 2     # what a reader that's a process may take, over what it had as it started
UNREADABLE_SAID = "A file couldn't be read on this phone."
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")   # JSON's own


# ---------------------------------------------------------------- values as JSON

def encode(value):
    """value as JSON, in bytes: dicts with text keys, lists (a tuple is one), text, finite numbers, True, False and None;
    and, as a dict of one key JSON's own text never has, a fhir.Decimal with how it was written, bytes and a Handed.
    TypeError for anything else."""
    from .importers.fhir import Decimal

    def plain(v):
        if v is None or isinstance(v, (str, bool, int)):
            return v
        if isinstance(v, Decimal):
            return {"\0n": v.text}
        if isinstance(v, float):
            if not math.isfinite(v):
                raise TypeError("not a number JSON has")
            return v
        if isinstance(v, (list, tuple)):
            return [plain(x) for x in v]
        if isinstance(v, dict):
            for k in v:
                if not isinstance(k, str) or k.startswith("\0"):
                    raise TypeError("a key that isn't text, or is one of encode's own")
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, (bytes, bytearray, memoryview)):
            return {"\0b": base64.b64encode(v).decode("ascii")}
        if isinstance(v, Handed):
            return {"\0f": [v.at, v.size, v.name]}
        raise TypeError(f"{type(v).__name__} isn't a plain value")

    value = plain(value)
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8", "surrogatepass")
    except ValueError:   # a whole number too long to write
        raise TypeError("not a number JSON has") from None


def decode(raw, files_fd=None):
    """The value encode wrote as raw. ValueError, or RecursionError, for anything it can't have written, and for JSON that
    would take more memory than an importer's may (common.JSON_MEMORY). A Handed is a span of the open file files_fd, and
    never past its end; without one, as in a reader's answer, any is refused."""
    from .importers.fhir import Decimal
    end = 0 if files_fd is None else os.fstat(files_fd).st_size

    def special(d):
        k = next((k for k in d if k.startswith("\0")), None)
        if k is None:
            return d
        v = d[k]
        if len(d) == 1:
            if k == "\0n" and isinstance(v, str) and len(v) <= 1000 and _NUMBER.fullmatch(v):
                return Decimal(v)
            if k == "\0b" and isinstance(v, str):
                return base64.b64decode(v, validate=True)   # (binascii.Error is a ValueError)
            if k == "\0f" and files_fd is not None and isinstance(v, list) and len(v) == 3 \
                    and type(v[0]) is int and type(v[1]) is int and isinstance(v[2], str):
                span = Handed(files_fd, *v)
                if span.at + span.size <= end:
                    return span
        raise ValueError("not something encode writes")

    def constant(_):
        raise ValueError("not a number JSON has")

    if json_cost_bytes(raw) > JSON_MEMORY:
        raise ValueError("too much to hold")
    return json.loads(raw.decode("utf-8", "surrogatepass"), object_hook=special, parse_constant=constant)


# ---------------------------------------------------------------- the reader

def _write(fd, kind, body=b""):
    raw = memoryview(HEAD.pack(1 + len(body), kind) + body)
    while raw:
        raw = raw[os.write(fd, raw):]


def _whole(fd):
    """All of an open file, wherever its other holders have read to."""
    out, at = [], 0
    while piece := os.pread(fd, PIECE_BYTES, at):
        out.append(piece)
        at += len(piece)
    return b"".join(out)


def serve(job_fd, files_fd, out_fd, alone):
    """The one job in job_fd (sandbox.run's: a function by its module and name, and its arguments, whose Handed files are
    spans of files_fd), answered in frames on out_fd, which is closed at the end. alone: this process is only for the
    job, so its memory is capped first, and the app's settings and clock are taken from the job."""
    try:
        _serve(job_fd, files_fd, out_fd, alone)
    finally:
        os.close(out_fd)


def _serve(job_fd, files_fd, out_fd, alone):
    write = functools.partial(_write, out_fd)

    def send(value):
        if isinstance(value, (bytes, bytearray, memoryview)):
            for i in range(0, len(value), PIECE_BYTES):
                write(PIECE, bytes(value[i:i + PIECE_BYTES]))
        else:
            write(MESSAGE, encode(value))

    with contextlib.suppress(BrokenPipeError):   # the app listens no more
        write(UP)
        try:
            if alone:
                _cap_memory()
            job = decode(_whole(job_fd), files_fd)
            if alone:
                _as_the_app(job)
            module, name = job["target"].split(":")
            fn = getattr(importlib.import_module(module), name)
            try:
                said = fn(send, *job["args"])
            except Unreadable:
                return write(WORDS, encode(UNREADABLE_SAID))
            except ValueError as e:
                if not said_by_the_app(e):   # Python's own words, about the code: nothing to tell a person
                    raise
                return write(WORDS, encode(str(e)))
            write(RESULT, encode(said))
        except BrokenPipeError:
            raise
        except MemoryError:
            write(REFUSED)
        except Exception as e:   # weakened: whatever else a file made an importer raise is said as where, never what
            from .tracebacks import quiet_traceback
            write(CRASHED, encode(quiet_traceback(e)))


def _cap_memory():
    """At most MEMORY more than this process has now. Of its address space, so what the system laid out for it before Python
    started (gigabytes, on Android) is counted first."""
    try:
        import resource
        with open("/proc/self/statm", encoding="ascii") as f:
            most = int(f.read().split()[0]) * resource.getpagesize() + MEMORY
        resource.setrlimit(resource.RLIMIT_AS, (most, most))
    except (ImportError, OSError, ValueError):   # no such limit here: the system's own is left
        pass


def _as_the_app(job):
    """The settings and the clock an importer reads, as the app holds them: nothing else is known here."""
    from . import clock, config
    config.PHONE = True
    given = job["settings"]
    config.lookup = lambda name, have=None: ("default", given[name] if name in given else config.VARS[name].default)
    clock.OFFSET = job["clock"]


# ---------------------------------------------------------------- the reader as a thread

class _Ended(BaseException):
    """Raised in a reader's thread to stop it: no Exception, so nothing that passes over a file's errors passes over it."""


def _raise_in(thread, what):
    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread), None if what is None else ctypes.py_object(what))


def in_thread(job_fd, files_fd):
    """A reader for sandbox.reader where no process can be started (an iPhone; the tests): serve in a thread of this
    process, with copies of its own of both files. Returns the pipe its answer comes through, the caller's to close, and
    what stops it, which may be called at any time and again. A thread is stopped at the next thing Python does in it, so one
    busy inside a single long call goes on to that call's end, its answer unheard. Its memory can't be capped."""
    mine, over, lock = [], False, threading.Lock()   # mine: the files the thread closes
    try:
        mine += [os.dup(job_fd), os.dup(files_fd)]
        r, w = os.pipe()
    except OSError:
        for fd in mine:
            os.close(fd)
        raise
    mine.append(w)

    def work():
        nonlocal over
        while True:   # what stops it can land anywhere here too: done again until it's all done
            try:
                if not over:
                    try:
                        _serve(*mine, False)
                    finally:
                        with lock:
                            over = True   # nothing is raised in this thread from here on
                _raise_in(threading.get_ident(), None)   # but one raised just before may wait
                while mine:
                    os.close(mine.pop())
                return
            except _Ended:
                over = True

    thread = threading.Thread(target=work, name="sanguity-reader", daemon=True)
    try:
        thread.start()
    except RuntimeError as e:   # no more threads
        for fd in (r, *mine):
            os.close(fd)
        raise OSError(str(e)) from None

    def stop():
        for _ in range(20):   # (2 s) again, should something have swallowed the last one
            with lock:
                if not over and thread.is_alive():
                    _raise_in(thread.ident, _Ended)
            thread.join(0.1)
            if not thread.is_alive():
                return
    return r, stop
