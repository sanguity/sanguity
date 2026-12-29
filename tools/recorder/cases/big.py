"""Ten years of records: demo/generate.py --big, loaded as demo.add loads the demo (server/demo.py add, _generate)."""
import os, subprocess, sys
from datetime import datetime, timezone

from record import Case

BASE = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
END = "2026-11-15"


def cases(fixtures):
    return [Case("big", "UTC", BASE, _load)]


def _load(run):
    from server import crypto, demo, profiles, records, watch_store
    db, pid = run.db, run.pid
    base = profiles.imported_dir(pid)
    os.makedirs(base, mode=0o700, exist_ok=True)
    new = os.path.join(base, profiles.UNPACKING + "big")
    made = subprocess.run([sys.executable, "-I", demo.GENERATOR, new, "--end", END, "--big", "--watch",
                           os.path.join(new, "watch")], capture_output=True, text=True, timeout=600)
    if made.returncode:
        raise RuntimeError("the generator failed: " + (made.stderr.strip().splitlines() or [str(made.returncode)])[-1])
    for folder, _, names in sorted(os.walk(new)):   # sealed as the profile's folder keeps them (demo._generate)
        for name in sorted(names):
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                body = f.read()
            if crypto.needs_resealing(body[:8]):
                crypto.write_file(path, body)
    summary = demo._watch_summary(new)

    def then(db, data, folder):
        if summary:
            watch_store.save_import(db, pid, summary, import_id=records.imports(db, pid)[-1])
        demo.own_parts(db, pid, data, folder=folder)
    profiles.import_dataset(db, pid, new, then=then, unpacked=True)
