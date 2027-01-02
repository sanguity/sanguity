"""ocr_run: how 0.4.2 runs Tesseract. Each line is "run", what it is asked for and how it is then started, both as JSON:
ocr._tesseract's command line (after `nice`, with TESSERACT and FOLDER for the two paths) and the whole of its
environment. Nothing is started: subprocess.run is stood in for."""
import itertools, os, shutil, subprocess, sys
from unittest import mock

from pycompat_tables._labs import ROOT, line

CRATE = "server"


def started(ocr, path, codes, dpi, page, tsv):
    seen = {}

    def run(command, **given):
        seen.update(args=command, env=given["env"], folder=given["cwd"])
        return subprocess.CompletedProcess(command, 0, b"", b"")

    env = {k: v for k, v in os.environ.items() if k != "PATH"} | ({} if path is None else {"PATH": path})
    with mock.patch.object(ocr.subprocess, "run", run), mock.patch.object(ocr, "binary", lambda: "TESSERACT"), \
            mock.patch.object(shutil, "which", lambda name: None), mock.patch.dict(os.environ, env, clear=True):
        ocr._tesseract(b"", "FOLDER", codes, ocr.time.monotonic() + 60, dpi, page, tsv)
    assert seen["folder"] == "FOLDER"
    return {"args": seen["args"], "env": dict(sorted(seen["env"].items()))}


def lines():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import ocr
    for codes, dpi, page, tsv in itertools.product((["eng"], ["eng", "deu", "chi_sim"]), (None, 0, 200), (None, 0, 7), (False, True)):
        yield line("run", {"path": "/usr/bin:/bin", "codes": codes, "dpi": dpi, "page": page, "tsv": tsv},
                   started(ocr, "/usr/bin:/bin", codes, dpi, page, tsv))
    yield line("run", {"path": None, "codes": ["eng"], "dpi": None, "page": None, "tsv": False},
               started(ocr, None, ["eng"], None, None, False))
