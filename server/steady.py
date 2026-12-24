"""A big file's records without a standstill of the phone app: while Python takes one text apart, or looks through all there is
for garbage, nothing else of it runs, the screen neither (phone mode only: elsewhere nothing here does anything of its own).

  loads(text)       json.loads, that others can run in the middle of
  dumps(obj)        json.dumps, a piece at a time: for a whole profile's records or a whole read, no smaller thing
  start(), stop()   with the engine: a look for garbage goes through what came since the last one, not through all of a big
                    file's records each time. What was seen in use is set aside (gc.freeze): it's freed as it's let go of, as
                    ever, but for what only holds itself, which waits for all()
  all()             everything is gone through again at the next look: after a job, and as the app leaves the screen
"""
import gc, itertools, json

from . import config

PIECE = 2000   # things written in one go
DEEP = 4       # a read's own object, its data, the lab series, one of them: that's where its results are


def _same(d):
    return d


def loads(text):
    """json.loads. Its C code runs a function of Python's for each object in the text, and that's where others get their turn."""
    return json.loads(text, object_hook=_same) if config.PHONE else json.loads(text)


def dumps(obj, **how):
    """json.dumps, in pieces: of a longer list or object PIECE things at a time, DEEP levels down."""
    if not config.PHONE:
        return json.dumps(obj, **how)
    comma = (how.get("separators") or (", ", ": "))[0]

    def said(v, deep):
        if not v or not isinstance(v, (dict, list)) or not deep and len(v) <= PIECE:
            return json.dumps(v, **how)
        if isinstance(v, dict):
            if len(v) > PIECE:
                return "{" + comma.join(json.dumps(dict(few), **how)[1:-1] for few in itertools.batched(v.items(), PIECE)) + "}"
            return "{" + comma.join(json.dumps({k: 0}, **how)[1:-2] + said(x, deep - 1) for k, x in v.items()) + "}"
        if len(v) > PIECE:
            return "[" + comma.join(json.dumps(v[n:n + PIECE], **how)[1:-1] for n in range(0, len(v), PIECE)) + "]"
        return "[" + comma.join(said(x, deep - 1) for x in v) + "]"
    return said(obj, DEEP)


def _looked(phase, info):
    if phase == "stop" and info["generation"] == 2:
        gc.freeze()


def start():
    stop()
    if config.PHONE:
        gc.callbacks.append(_looked)


def stop():
    if _looked in gc.callbacks:
        gc.callbacks.remove(_looked)
        gc.unfreeze()


def all():
    if _looked in gc.callbacks:
        gc.unfreeze()
