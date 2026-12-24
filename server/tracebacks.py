"""Tracebacks as the app logs them (#203): where, never what. Imported by main.py's log filter and by the child
process an upload is read in (sandbox.py), which sends its own to the server this way."""
import dis, re, traceback

_OWN = re.compile(r"(?:^|/)(server/(?:[a-z_]+/)*[a-z0-9_]+\.py)$")   # one of the engine's files, wherever a phone has it


def chain(exc):
    """exc and what each was raised while handling, the first one raised first, as Python prints them."""
    out, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        out.append(exc)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return out[::-1]


def places(exc):
    """What a phone logs of an error: each exception's type and the engine's own files and lines it went through, as
    "KeyError at server/jobs.py:233", with no path of the phone's, no other code and no message."""
    out = []
    for e in chain(exc):
        at = [f"{m[1]}:{f.lineno}" for f in traceback.extract_tb(e.__traceback__) if (m := _OWN.search(f.filename))]
        out.append(type(e).__name__ + (" at " + ", ".join(at) if at else ""))
        if isinstance(getattr(e, "child_traceback", None), str):   # (sandbox._places: such places alone)
            out[-1] += "; in the reader: " + e.child_traceback
    return "\nthen ".join(out)


def said_by_the_app(exc):
    """Whether an error was raised by a line of the app's own code (a `raise`), so its message is in the app's words: Python's
    own ("not enough values to unpack") comes from a line that raises nothing itself, or from a library's."""
    tb = exc.__traceback__
    if tb is None:
        return False
    while tb.tb_next:
        tb = tb.tb_next
    return tb.tb_frame.f_globals.get("__name__", "").split(".")[0] == __name__.split(".")[0] and \
        dis.opname[tb.tb_frame.f_code.co_code[tb.tb_lasti]] == "RAISE_VARARGS"


def quiet_traceback(exc):
    """A traceback with where each exception happened (file, line, function, the line of code) and its type, but not
    its message, nor its cause's or context's: an importer's message quotes a file's name, and an unexpected
    KeyError or ValueError can quote a record's text (#203). For an importer that failed in the child process an upload
    is read in (sandbox.Crashed, #1186), the child's own, as it sent it, follows: where in the importer it failed."""
    parts = []
    for e in chain(exc):
        frames = "".join(traceback.format_list(traceback.extract_tb(e.__traceback__)))
        parts.append(f"Traceback (most recent call last):\n{frames}{type(e).__module__}.{type(e).__qualname__}"
                     " (its message isn't logged: it may quote records)")
        if isinstance(getattr(e, "child_traceback", None), str):
            parts[-1] += "\n\nIn the child process it was read in:\n\n" + e.child_traceback
    return "\n\nWhile handling that, another exception:\n\n".join(parts)
