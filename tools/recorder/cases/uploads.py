"""Every upload case of the sample pack (tools/make_samples.py CASES, the folders of tests/fixtures/importers), each
taken down the path a person's upload takes: uploaded, read, chosen from where it asks, saved."""
import datetime, os

import make_samples
from record import Case

BASE = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()


def cases(fixtures):
    folder = os.path.join(fixtures, "importers")
    listed = {(imp, case) for imp, case, _ in make_samples.CASES}
    have = make_samples.case_folders(folder)
    if have != listed:
        raise ValueError("The case folders and tools/make_samples.py CASES differ: "
                         + ", ".join(f"{imp}/{case}" for imp, case in sorted(have ^ listed)))
    return [Case(f"upload/{imp}/{case}", "UTC", BASE, _load(os.path.join(folder, imp, case)))
            for imp, case, _ in make_samples.CASES]


def _load(folder):
    def load(run):
        job = run.upload(folder)
        if job["state"] != "done":
            raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")
    return load
