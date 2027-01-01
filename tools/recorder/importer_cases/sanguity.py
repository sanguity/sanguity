"""The calls of Sanguity's own export (sanguity) that no test makes (calls.py): its fixtures whole, cut and changed, and files
written here that it refuses or reads nothing of."""
import calls

SEED, COUNT = 1383, 20   # of the places a fixture is cut at, and of the bytes changed
FIXTURES = ("importers/sanguity/*", "export/*")
HAND = (
    ("not-an-export", {"data.json": "{\"app\":\"sanguity\"}"}),
)


def cases():
    return calls.made("sanguity", FIXTURES, HAND, seed=SEED, count=COUNT)
