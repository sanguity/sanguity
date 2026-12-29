"""All the upload cases into one profile, one after another in the order of their names: what each import makes of what
the ones before it left (duplicates skipped, the same test in another unit asked about, sources side by side). The
layers are written once, at the end."""
import os
from datetime import datetime, timezone

import make_samples
from record import Case

BASE = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()


def cases(fixtures):
    folders = [os.path.join(fixtures, "importers", imp, case)
               for imp, case in sorted((imp, case) for imp, case, _ in make_samples.CASES)]
    return [Case("together", "UTC", BASE, _load(folders))]


def _load(folders):
    def load(run):
        from server import jobs
        for folder in folders:
            try:
                job = run.upload(folder)
            except jobs.Refused as e:
                job = _answered(run, e)
            if job["state"] not in ("done", "discarded"):   # discarded: nothing in it is new
                raise RuntimeError(f"{os.path.basename(folder)} ended {job['state']}: {job.get('message')}")
    return load


def _answered(run, refused):
    """The last upload's review asks what a test in another unit is: the first choice offered to each question that has
    to be answered, and saved. refused is raised again where it asked nothing."""
    from server import jobs, unitreview
    job = run.before[-1]
    picks = {e["ref"]: {"choice": unitreview.offers(e)[0]} for e in job.get("units") or []
             if e.get("exact") and not e.get("sure")}
    if not picks:
        raise refused
    run._choices.append({"units": picks})
    jobs.confirm(run.db, run.pid, job["id"], run.uid, units=picks)
    jobs.run(job["id"])
    run.job = jobs.get(run.db, run.pid, job["id"], run.uid)
    return run.job
