"""The profile's records as the page reads them (records.assemble)."""
from server import records

NAME = "assembled"


def record(run):
    return records.assemble(run.db, run.pid)
