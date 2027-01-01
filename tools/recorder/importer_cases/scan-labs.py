"""The calls of scanned lab reports (scan-labs) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ()
HAND = (
    ("no-words", {"report.pdf": "made up"}),
    ("two-files", {"a.pdf": "made up", "b.pdf": "made up"}),
)


def cases():
    return calls.made("scan-labs", FIXTURES, HAND, seed=SEED, count=COUNT)
