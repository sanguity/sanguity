"""The files under tests/fixtures an importer takes that are in no upload case (tools/make_samples.py CASES), each
uploaded as a person would: family history from a health summary and from FHIR, a whole Apple Health export (heights,
cycle records, with cycle tracking on), an export from before documents had names, and a portal folder a setup build reads."""
import os
from datetime import datetime, timezone

from record import Case

BASE = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
# files and folders ("…/", uploaded whole) under tests/fixtures
ACCEPTED = ("apple_health/", "build/mychart-20261101/", "export/before-names.zip", "family/family-ccda.xml",
            "family/family-fhir.json")


def cases(fixtures):
    return [Case(f"accepted/{rel.rstrip('/')}", "UTC", BASE,
                 _load(os.path.join(fixtures, *rel.rstrip("/").split("/")))) for rel in ACCEPTED]


def _load(path):
    def load(run):
        if os.path.basename(path) == "apple_health":   # its cycle records are kept only while tracking is on
            from server import cycle_tracking, db as dbm, watch_keys
            with dbm.transaction(run.db):   # as Settings turns it on
                watch_keys.rotate(run.db, run.pid, run.uid)
                cycle_tracking.turn(run.db, run.pid, True, run.uid)
        job = run.upload(path)
        if job["state"] != "done":
            raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")
    return load
