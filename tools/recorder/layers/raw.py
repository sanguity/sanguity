"""The profile's records as they were imported (records.assemble, raw): what Export everything starts from."""
from server import records

NAME = "raw"


def record(run):
    return records.assemble(run.db, run.pid, raw=True)
