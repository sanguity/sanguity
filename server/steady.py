"""A big file's records without a standstill of the phone app: while Python takes one text apart, or looks through all there is
for garbage, nothing else of it runs, the screen neither (phone mode only: elsewhere nothing here does anything of its own).

  loads(text)       json.loads, that others can run in the middle of
  dumps(obj)        json.dumps, a piece at a time: for a whole profile's records or a whole read, no smaller thing
  start(), stop()   with the engine: a look for garbage goes through what came since the last one, not through all of a big
                    file's records each time. What was seen in use is set aside (gc.freeze): it's freed as it's let go of, as
                    ever, but for what only holds itself, which waits for all()
  all()             everything is gone through again at the next look: after a job, and as the app leaves the screen
"""
import gc, json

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
    write = json.JSONEncoder(**how).encode   # (json.dumps makes one anew each time)

    def size(v, deep):
        """How many things are in v, as far as DEEP levels down; over PIECE it's not counted on."""
        n = len(v)
        if deep:
            for x in v.values() if isinstance(v, dict) else v:
                if n > PIECE:
                    break
                if x and isinstance(x, (dict, list)):
                    n += size(x, deep - 1)
        return n

    def said(v, deep):
        """v's, a dict or list with more than PIECE things in it: small ones beside each other are written in one go."""
        is_dict = isinstance(v, dict)
        parts, few, n = [], [], 0

        def done():
            nonlocal few, n
            if few:
                parts.append(write(dict(few) if is_dict else few)[1:-1])
            few, n = [], 0
        for it in v.items() if is_dict else v:
            x = it[1] if is_dict else it
            its = 1 + size(x, deep - 1) if deep and x and isinstance(x, (dict, list)) else 1
            if its > PIECE:
                done()
                parts.append((write({it[0]: 0})[1:-2] if is_dict else "") + said(x, deep - 1))
                continue
            few.append(it)
            n += its
            if n >= PIECE:
                done()
        done()
        return ("{%s}" if is_dict else "[%s]") % comma.join(parts)
    return said(obj, DEEP) if isinstance(obj, (dict, list)) and size(obj, DEEP) > PIECE else write(obj)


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
