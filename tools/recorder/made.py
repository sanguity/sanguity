"""made.json, what a recording says of itself (README.md): for record.py, and for any other writer of a recording.
Standard library only, with canon."""
import hashlib, os, platform, sqlite3, subprocess, unicodedata
from importlib import metadata

import canon

# the files of the code's top folder the server reads; with server/ and GENERATOR they are what made.json's "code" names
ROOT_JSON = ("lab-aliases.json", "lab-test-pages.json", "condition-presets.json", "explanations.json",
             "corrections.json")
GENERATOR = "demo/generate.py"   # what makes the demo's and --big's records


def _code(code):
    """{"commit"} of a checkout whose server/, ROOT_JSON and GENERATOR are as committed, or else {"digest"} of those
    files."""
    def git(*args):
        return subprocess.run(["git", "-C", code, *args], capture_output=True, text=True, check=True).stdout.strip()
    there = [name for name in ROOT_JSON if os.path.isfile(os.path.join(code, name))]
    try:
        # --ignored for the top files: git is told to leave corrections.json out, and the server reads it all the same
        if os.path.exists(os.path.join(code, ".git")) and not git("status", "--porcelain", "--", "server", GENERATOR, *ROOT_JSON) \
                and not (there and git("status", "--porcelain", "--ignored", "--", *there)):
            return {"commit": git("rev-parse", "HEAD")}
    except (OSError, subprocess.CalledProcessError):
        pass
    paths = [os.path.join(code, name) for name in (*there, GENERATOR) if os.path.isfile(os.path.join(code, name))]
    for d, dirs, names in os.walk(os.path.join(code, "server")):
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        paths += [os.path.join(d, name) for name in sorted(names)]
    digest = hashlib.sha256()
    for path in paths:
        with open(path, "rb") as f:
            digest.update(os.path.relpath(path, code).encode() + b"\0" + hashlib.sha256(f.read()).digest())
    return {"digest": "sha256:" + digest.hexdigest()}


def write(out, code, cases, *, done=False, private=False):
    """out/made.json. cases: {case id: [layer names]}, everything the recording is meant to hold, so it is written once
    before the first case and again, with done, after the last. private: what was recorded came from someone's own
    files."""
    value = {"format": canon.FORMAT, "code": _code(code), "python": platform.python_version(),
             "sqlite": sqlite3.sqlite_version, "unicode": unicodedata.unidata_version,
             "pypdf": metadata.version("pypdf"), "cases": cases}
    if private:
        value["private"] = True
    if done:
        value["done"] = True
    whole = os.path.join(out, "made.json")
    with open(whole + ".part", "w", encoding="ascii", newline="\n") as f:
        f.write(canon.dumps(value))
    os.replace(whole + ".part", whole)
