"""(#1186) Run a function in a forked child under a time limit and, optionally, a memory limit, for the tests that show
an import file can't stop the server or run it out of memory: what it returned, or that it ran out of either.

  r = bounded.run(csv_labs.parse, files, seconds=5, memory_mb=300)
  r = bounded.run(csv_labs.parse, files, cpu_seconds=5)   # the child's processor time, with seconds= (default 10) as the
                                                           # clock's backstop for a child that waits instead of working
  self.assertTrue(r.ok, r)          # r.why: "timed out after 5 s", "MemoryError", ...; r.value: what fn returned

The child's memory limit is on its address space, over what the test process already holds when it forks; a function
that needs more raises MemoryError there, as it would in a server given that much. Linux only (fork, /proc)."""
import os, pickle, resource, select, signal, time, traceback


class Result:
    def __init__(self, ok, value=None, why="", seconds=0.0):
        self.ok, self.value, self.why, self.seconds = ok, value, why, seconds

    def __repr__(self):
        return f"<{'ok' if self.ok else self.why} in {self.seconds:.2f} s>"


def _address_space():
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmSize:"):
                return int(line.split()[1]) * 1024
    return 0


def run(fn, *args, seconds=10.0, memory_mb=None, cpu_seconds=None, **kw):
    r, w = os.pipe()
    t0 = time.monotonic()
    pid = os.fork()
    if pid == 0:   # the child: run it, send back (ok, value or why), and leave without running the parent's clean-up
        os.close(r)
        try:
            if cpu_seconds:   # the child's own processor time, not the clock: a busy machine doesn't count against it
                limit = int(cpu_seconds) + (cpu_seconds > int(cpu_seconds))
                resource.setrlimit(resource.RLIMIT_CPU, (limit, limit + 1))   # SIGXCPU at the soft limit ends it
            if memory_mb:
                cap = _address_space() + memory_mb * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
            try:
                out = (True, fn(*args, **kw))
            except MemoryError:
                out = (False, "MemoryError")
            except BaseException as e:   # noqa: BLE001  the test says what went wrong
                out = (False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=5)}")
            try:
                data = pickle.dumps(out)
            except Exception as e:   # noqa: BLE001
                data = pickle.dumps((False, f"result not picklable: {e}"))
            with os.fdopen(w, "wb") as f:
                f.write(data)
        finally:
            os._exit(0)
    os.close(w)
    chunks, deadline = [], t0 + seconds
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([r], [], [], left)[0]:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                return Result(False, why=f"timed out after {seconds:g} s", seconds=time.monotonic() - t0)
            piece = os.read(r, 1 << 16)
            if not piece:
                break
            chunks.append(piece)
    finally:
        os.close(r)
    _, status = os.waitpid(pid, 0)
    took = time.monotonic() - t0
    if not chunks:
        if cpu_seconds and os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGXCPU:
            return Result(False, why=f"used more than {cpu_seconds:g} s of processor time", seconds=took)
        return Result(False, why=f"the child ended with status {status} and no answer", seconds=took)
    ok, value = pickle.loads(b"".join(chunks))
    return Result(True, value, seconds=took) if ok else Result(False, why=value, seconds=took)
