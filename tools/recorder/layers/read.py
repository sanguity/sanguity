"""What every importer makes of the files (importers.read), best first, with cycle records off and on; and any
importer whose detect raised or that didn't load."""
import importlib, pkgutil

import canon
from server import importers

NAME = "read"


def _detect(mod, files):
    """(score, None), or (0.0, what detect raised): importers.scores would only log that."""
    try:
        return min(max(float(mod.detect(files) or 0.0), 0.0), 1.0), None
    except Exception as e:
        return 0.0, canon.Refused(type(e).__name__, str(e))


def _left_out(loaded):
    """(module, why) for each module of the folder that should be an importer and isn't among those loaded."""
    have = {mod.__name__.rsplit(".", 1)[1] for mod in loaded}
    for info in pkgutil.iter_modules(importers.__path__):
        name = info.name
        if name.startswith("_") or name in importers.NOT_IMPORTERS or info.ispkg or name in have:
            continue
        try:
            importlib.import_module(f"{importers.__name__}.{name}")
            yield name, canon.Refused("LeftOut", "the module doesn't keep to the importers' contract")
        except Exception as e:
            yield name, canon.Refused(type(e).__name__, str(e))


def record(run):
    from record import Failed
    if run.folder is None:
        return None
    files = importers.files_in(run.folder)
    loaded = importers.importers()
    ranked = sorted(((*_detect(mod, files), mod) for mod in loaded), key=lambda x: (-x[0], x[2].NAME))
    out, raised = {}, []
    for score, broke, mod in ranked:
        one = out[mod.NAME] = {"score": broke or score}
        if broke:
            raised.append(mod.NAME)
        for label, cycle in (("cycle off", False), ("cycle on", True)):
            try:
                one[label] = importers.read(lambda name: None, mod.NAME, files, cycle)
            except ValueError as e:   # its refusal, in the words a person is shown
                one[label] = canon.Refused(type(e).__name__, str(e))
            except Exception as e:
                one[label] = canon.Refused(type(e).__name__, str(e))
                raised.append(mod.NAME)
    for name, why in _left_out(loaded):
        out[name] = {"loaded": why}
        raised.append(name)
    if raised:
        raise Failed(f"importers raised or didn't load: {', '.join(dict.fromkeys(raised))}", out)
    return out
